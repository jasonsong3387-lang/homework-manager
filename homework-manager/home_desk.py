"""Shared entrance tablet. Schedules and attendance live beside the family data."""

import asyncio
import calendar
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import secrets
import sqlite3
import time
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

import parent_push

KOREA = timezone(timedelta(hours=9))
Arrival = Literal["귀가", "잠시 들름", "외출"]
UNDO_SECONDS = 10


class Attendance(BaseModel):
    child: str
    status: Arrival


class UndoAttendance(BaseModel):
    token: str = Field(min_length=32, max_length=64)


class ScheduleDetails(BaseModel):
    child: str
    title: str = Field(min_length=1, max_length=100)
    reward_allowed: bool | None = None


class WeeklySchedule(ScheduleDetails):
    weekdays: list[Literal[0, 1, 2, 3, 4, 5, 6]] = Field(default_factory=list, max_length=7)


class RewardRequest(BaseModel):
    child: str
    item: int
    day: date
    goal_type: Literal["A", "B"]
    amount: int = Field(strict=True, ge=1, le=1000000)


class Schedule(WeeklySchedule):
    day: date
    weekly: bool = False


class DatedSchedule(ScheduleDetails):
    day: date


class Completion(BaseModel):
    child: str
    day: date
    item: int
    done: bool


@contextmanager
def _db(data_file):
    path = Path(data_file).resolve().with_name(".home-desk.sqlite3")
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT, child TEXT NOT NULL, title TEXT NOT NULL,
            start_day TEXT NOT NULL, weekly INTEGER NOT NULL, reward_allowed INTEGER NOT NULL DEFAULT 0)""")
        if not any(row["name"] == "reward_allowed" for row in db.execute("PRAGMA table_info(schedules)")):
            db.execute("BEGIN IMMEDIATE")
            if not any(row["name"] == "reward_allowed" for row in db.execute("PRAGMA table_info(schedules)")):
                db.execute("ALTER TABLE schedules ADD COLUMN reward_allowed INTEGER NOT NULL DEFAULT 0")
            db.commit()
        db.execute("""CREATE TABLE IF NOT EXISTS checks (
            item INTEGER NOT NULL, day TEXT NOT NULL, PRIMARY KEY (item, day))""")
        db.execute("""CREATE TABLE IF NOT EXISTS schedule_weekdays (
            item INTEGER PRIMARY KEY, mask INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS attendance (
            id INTEGER PRIMARY KEY AUTOINCREMENT, child TEXT NOT NULL, status TEXT NOT NULL,
            recorded_at TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS attendance_undo (
            token TEXT PRIMARY KEY, attendance_id INTEGER NOT NULL UNIQUE, expires REAL NOT NULL)""")
        yield db


def _today_attendance(db, now):
    today = now.date()
    return db.execute(
        """SELECT id, child, status, recorded_at FROM attendance
           WHERE recorded_at >= ? AND recorded_at < ?
             AND NOT EXISTS (SELECT 1 FROM attendance_undo
                 WHERE attendance_id = attendance.id AND expires > ?)
           ORDER BY id DESC""",
        (today.isoformat(), (today + timedelta(days=1)).isoformat(), now.timestamp()),
    ).fetchall()


def _attendance_line(event):
    recorded = datetime.fromisoformat(event["recorded_at"]).astimezone(KOREA)
    period = "오전" if recorded.hour < 12 else "오후"
    return f'{event["child"]} · {event["status"]} · {period} {recorded.hour % 12 or 12}:{recorded.minute:02}'


def _send_attendance(path, event_id):
    now = datetime.now(KOREA)
    with _db(path) as db:
        event = db.execute(
            "SELECT id, child, status, recorded_at FROM attendance WHERE id = ?", (event_id,)
        ).fetchone()
        if not event:
            return
        earlier = [row for row in _today_attendance(db, now) if row["id"] < event_id]
    message = {"title": _attendance_line(event), "body": "오늘의 현관 기록", "destination": "door"}
    more = "\n나머지 기록은 알림을 눌러 확인해 주세요."
    if not earlier:
        message["body"] = "오늘의 현관 기록은 알림을 눌러 확인할 수 있어요."
    for row in earlier:
        body = message["body"] + "\n" + _attendance_line(row)
        # Reserve room for encryption overhead and the link hint in the push payload.
        if len(json.dumps({**message, "body": body + more})) > 3000:
            message["body"] += more
            break
        message["body"] = body
    parent_push.notify(path, message)


async def _notify_after_undo(path, event_id, deadline):
    await asyncio.sleep(max(0, deadline - time.time()))
    await run_in_threadpool(_send_attendance, path, event_id)


def _occurs(row, day):
    start = date.fromisoformat(row["start_day"])
    if row["mask"] is not None:
        return day >= start and bool(row["mask"] & (1 << ((day.weekday() + 1) % 7)))
    return start == day or (row["weekly"] and day >= start and start.weekday() == day.weekday())


def _bearer(header):
    kind, _, token = header.partition(" ")
    return token if kind.lower() == "bearer" else ""


def _reward_occurrences(child):
    return {
        (task["desk_item"], task["desk_day"]): "approved" if task.get("approved") else "pending"
        for key in ("subjects_a", "subjects_b")
        for tasks in child.get(key, {}).values()
        for task in tasks
        if "desk_item" in task and "desk_day" in task
    }


def make_router(data_path, load_data, require_parent, queue_reward):
    router = APIRouter(prefix="/api/home-desk")

    def child_record(child):
        record = load_data()["children"].get(child)
        if record is None:
            raise HTTPException(404, "목록에서 아이를 다시 골라 주세요.")
        return record

    @router.get("/month")
    def month(child: str, month: date, family: bool = False, manage: bool = False,
              authorization: str = Header(default="")):
        record = child_record(child)
        if family:
            require_parent(_bearer(authorization))
        first = month.replace(day=1)
        last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
        with _db(data_path()) as db:
            schedules = db.execute(
                """SELECT schedules.*, schedule_weekdays.mask FROM schedules
                   LEFT JOIN schedule_weekdays ON schedules.id = schedule_weekdays.item
                   WHERE child = ? ORDER BY schedules.id""", (child,)
            ).fetchall()
            checks = {(row["item"], row["day"]) for row in db.execute(
                """SELECT checks.* FROM checks JOIN schedules ON schedules.id = checks.item
                   WHERE schedules.child = ? AND day BETWEEN ? AND ?""",
                (child, first.isoformat(), last.isoformat()),
            )}
            history = []
            if family:
                history = [dict(row) for row in _today_attendance(db, datetime.now(KOREA))]
        days = {}
        occurrences = _reward_occurrences(record)
        for number in range(1, last.day + 1):
            day = first.replace(day=number)
            day_key = day.isoformat()
            days[day_key] = [
                {"id": row["id"], "title": row["title"], "weekly": bool(row["weekly"]),
                 "done": (row["id"], day_key) in checks,
                 "reward_allowed": bool(row["reward_allowed"]),
                 "reward_status": occurrences.get((row["id"], day_key))}
                for row in schedules if _occurs(row, day)
                or (row["id"], day_key) in checks or (row["id"], day_key) in occurrences
            ]
        rules = []
        if family or manage:
            for row in schedules:
                if not row["weekly"]:
                    continue
                mask = row["mask"]
                if mask is None:
                    weekday = (date.fromisoformat(row["start_day"]).weekday() + 1) % 7
                    mask = 1 << weekday
                rules.append({"id": row["id"], "title": row["title"], "weekly": True,
                              "reward_allowed": bool(row["reward_allowed"]),
                              "weekdays": [day for day in range(7) if mask & (1 << day)]})
        return {"days": days, "history": history, "rules": rules}

    @router.post("/attendance")
    def record(req: Attendance, tasks: BackgroundTasks):
        child_record(req.child)
        path = data_path()
        with _db(path) as db:
            db.execute("BEGIN IMMEDIATE")
            now = datetime.now(KOREA)
            deadline = now.timestamp() + UNDO_SECONDS
            db.execute("DELETE FROM attendance_undo WHERE expires <= ?", (now.timestamp(),))
            previous = db.execute(
                "SELECT status, recorded_at FROM attendance WHERE child = ? ORDER BY id DESC LIMIT 1",
                (req.child,),
            ).fetchone()
            if previous and previous["status"] == req.status and (
                now - datetime.fromisoformat(previous["recorded_at"])
            ).total_seconds() < 20:
                return {"recorded": False}
            event_id = db.execute(
                "INSERT INTO attendance (child, status, recorded_at) VALUES (?, ?, ?)",
                (req.child, req.status, now.isoformat()),
            ).lastrowid
            token = secrets.token_urlsafe(24)
            db.execute("INSERT INTO attendance_undo VALUES (?, ?, ?)", (token, event_id, deadline))
        tasks.add_task(_notify_after_undo, path, event_id, deadline)
        return {"recorded": True, "undo_token": token, "undo_seconds": UNDO_SECONDS}

    @router.post("/attendance/undo")
    def undo(req: UndoAttendance):
        with _db(data_path()) as db:
            db.execute("BEGIN IMMEDIATE")
            pending = db.execute(
                "SELECT attendance_id FROM attendance_undo WHERE token = ? AND expires > ?",
                (req.token, time.time()),
            ).fetchone()
            if not pending:
                raise HTTPException(409, "취소할 수 있는 시간이 지났어요.")
            db.execute("DELETE FROM attendance WHERE id = ?", (pending["attendance_id"],))
            db.execute("DELETE FROM attendance_undo WHERE token = ?", (req.token,))
        return {"success": True}

    @router.post("/schedule")
    def add(req: Schedule):
        child_record(req.child)
        title = req.title.strip()
        if not title:
            raise HTTPException(422, "일정 이름을 입력해 주세요.")
        if req.weekdays and not req.weekly:
            raise HTTPException(422, "정기 일정에만 요일을 지정할 수 있어요.")
        with _db(data_path()) as db:
            start = datetime.now(KOREA).date() if req.weekdays else req.day
            item = db.execute(
                "INSERT INTO schedules (child, title, start_day, weekly, reward_allowed) VALUES (?, ?, ?, ?, ?)",
                (req.child, title, start.isoformat(), req.weekly, bool(req.reward_allowed)),
            ).lastrowid
            if req.weekdays:
                mask = sum(1 << weekday for weekday in set(req.weekdays))
                db.execute("INSERT INTO schedule_weekdays VALUES (?, ?)", (item, mask))
        return {"success": True}

    @router.delete("/schedule/{item}")
    def remove(item: int, child: str):
        child_record(child)
        with _db(data_path()) as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("DELETE FROM schedules WHERE id = ? AND child = ?", (item, child)).rowcount:
                raise HTTPException(404, "이미 삭제된 일정입니다.")
            db.execute("DELETE FROM checks WHERE item = ?", (item,))
            db.execute("DELETE FROM schedule_weekdays WHERE item = ?", (item,))
        return {"success": True}

    @router.put("/schedule/{item}/weekly")
    def edit_weekly(item: int, req: WeeklySchedule):
        child_record(req.child)
        title = req.title.strip()
        if not title or not req.weekdays:
            raise HTTPException(422, "할 일 이름과 반복할 요일을 골라 주세요.")
        mask = sum(1 << weekday for weekday in set(req.weekdays))
        with _db(data_path()) as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                """UPDATE schedules SET title = ?, reward_allowed = COALESCE(?, reward_allowed)
                   WHERE id = ? AND child = ? AND weekly = 1""",
                (title, req.reward_allowed, item, req.child),
            ).rowcount:
                raise HTTPException(404, "정기 일정을 찾을 수 없어요.")
            db.execute("INSERT OR REPLACE INTO schedule_weekdays VALUES (?, ?)", (item, mask))
        return {"success": True}

    @router.put("/schedule/{item}/date")
    def edit_date(item: int, req: DatedSchedule):
        title = req.title.strip()
        if not title:
            raise HTTPException(422, "할 일 이름을 입력해 주세요.")
        new_day = req.day.isoformat()
        with _db(data_path()) as db:
            db.execute("BEGIN IMMEDIATE")
            child = child_record(req.child)
            row = db.execute(
                "SELECT start_day FROM schedules WHERE id = ? AND child = ? AND weekly = 0",
                (item, req.child),
            ).fetchone()
            if not row:
                raise HTTPException(404, "날짜별 일정을 찾을 수 없어요.")
            if new_day != row["start_day"] and (
                db.execute("SELECT 1 FROM checks WHERE item = ?", (item,)).fetchone()
                or (item, row["start_day"]) in _reward_occurrences(child)
            ):
                raise HTTPException(409, "완료하거나 보상을 요청한 일정은 날짜를 바꿀 수 없어요.")
            db.execute(
                """UPDATE schedules SET title = ?, start_day = ?, reward_allowed = COALESCE(?, reward_allowed)
                   WHERE id = ?""",
                (title, new_day, req.reward_allowed, item),
            )
        return {"success": True}

    @router.post("/reward")
    def request_reward(req: RewardRequest, tasks: BackgroundTasks):
        child_record(req.child)
        if req.day != datetime.now(KOREA).date():
            raise HTTPException(422, "오늘 할 일의 보상만 요청할 수 있어요.")
        with _db(data_path()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT schedules.*, schedule_weekdays.mask FROM schedules
                   LEFT JOIN schedule_weekdays ON schedules.id = schedule_weekdays.item
                   WHERE schedules.id = ? AND child = ?""", (req.item, req.child)
            ).fetchone()
            if not row or not _occurs(row, req.day):
                raise HTTPException(404, "오늘 요청할 수 있는 보상을 찾을 수 없어요.")
            if not row["reward_allowed"]:
                raise HTTPException(422, "이 할 일은 보상을 요청할 수 없어요.")
            if not db.execute("SELECT 1 FROM checks WHERE item = ? AND day = ?",
                              (req.item, req.day.isoformat())).fetchone():
                raise HTTPException(422, "오늘 할 일을 먼저 완료 체크해 주세요.")
            result = queue_reward(req.child, req.item, req.day.isoformat(), row["title"],
                                  req.goal_type, req.amount, tasks)
            if not result["success"]:
                raise HTTPException(409, result["message"])
        return {"success": True}

    @router.post("/check")
    def check(req: Completion):
        child_record(req.child)
        if req.day != datetime.now(KOREA).date():
            raise HTTPException(422, "오늘 날짜의 할 일만 체크할 수 있어요.")
        with _db(data_path()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT schedules.*, schedule_weekdays.mask FROM schedules
                   LEFT JOIN schedule_weekdays ON schedules.id = schedule_weekdays.item
                   WHERE schedules.id = ? AND child = ?""", (req.item, req.child)
            ).fetchone()
            if not row or not _occurs(row, req.day):
                raise HTTPException(404, "이 날짜의 할 일이 없어요.")
            args = (req.item, req.day.isoformat())
            if req.done:
                db.execute("INSERT OR IGNORE INTO checks VALUES (?, ?)", args)
            else:
                db.execute("DELETE FROM checks WHERE item = ? AND day = ?", args)
        return {"success": True}

    return router
