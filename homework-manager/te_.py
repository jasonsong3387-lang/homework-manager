import json
import os
import socket
import time
import secrets
from copy import deepcopy
from pathlib import Path
from pydantic import BaseModel, Field
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
import parent_push
from home_desk import make_router

# 기존 실행 폴더의 데이터 파일을 그대로 사용합니다.
# 업데이트 시 실사용 데이터의 위치를 변경하거나 이동하지 않습니다.
DATA_FILE = "homework_data.json"

# 기본 데이터 세팅 (송지유, 송지안 다자녀 기반 구조)
DEFAULT_DATA = {
    "children": {
        "송지유 👧🏻": {
            "pin": "1004",
            "goal_type": "A",
            "points": 0,
            "point_goal": 159000,
            "future_reward_requests": [],
            "reward_minutes": 0,
            "subjects_a": {
                "📖 국어": [
                    {"title": "교과서 3단원 읽기", "completed": False, "approved": False, "reward_minutes": 5},
                    {"title": "받아쓰기 틀린 단어 3번 쓰기", "completed": False, "approved": False, "reward_minutes": 5}
                ],
                "🧮 수학": [
                    {"title": "수학 익힘책 10-12쪽 풀기", "completed": False, "approved": False, "reward_minutes": 5}
                ]
            },
            "pending_rewards": [],
            "used_rewards_today": []  # 오늘 하루 동안 최종 사용(승인) 완료된 보상 목록
        },
        "송지안 👦🏻": {
            "pin": "1003",
            "goal_type": "A",
            "points": 0,
            "point_goal": 159000,
            "future_reward_requests": [],
            "reward_minutes": 0,
            "subjects_a": {
                "🔤 영어": [
                    {"title": "영어 단어 10개 외우기", "completed": False, "approved": False, "reward_minutes": 5}
                ],
                "🎨 예체능/기타": [
                    {"title": "리코더 연습 10분", "completed": False, "approved": False, "reward_minutes": 5}
                ]
            },
            "pending_rewards": [],
            "used_rewards_today": []  # 오늘 하루 동안 최종 사용(승인) 완료된 보상 목록
        }
    }
}

def load_data():
    """JSON 파일에서 데이터를 로드하고 안전하게 데이터 구조를 지유, 지안 규격으로 변환(Migration)합니다."""
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                
                # 구형 데이터 마이그레이션 및 필드 동기화
                if "children" not in data or not isinstance(data["children"], dict):
                    data = deepcopy(DEFAULT_DATA)
                
                # '첫째', '둘째' 한글 이름 임시 매핑 대응
                if "첫째 🧑" in data["children"]:
                    data["children"]["송지유 👧🏻"] = data["children"].pop("첫째 🧑")
                if "둘째 👧" in data["children"]:
                    data["children"]["송지안 👦🏻"] = data["children"].pop("둘째 👧")
                if "송지유 🧑" in data["children"]:
                    data["children"]["송지유 👧🏻"] = data["children"].pop("송지유 🧑")
                if "송지안 👧" in data["children"]:
                    data["children"]["송지안 👦🏻"] = data["children"].pop("송지안 👧")
                if "송지유 👧" in data["children"]:
                    data["children"]["송지유 👧🏻"] = data["children"].pop("송지유 👧")
                if "송지안 🧑" in data["children"]:
                    data["children"]["송지안 👦🏻"] = data["children"].pop("송지안 🧑")
                
                # 하위 자녀 데이터 필드 동기화 보완
                for child_name, child_data in data["children"].items():
                    if child_name == "송지유 👧🏻":
                        child_data["pin"] = "1004"
                    elif child_name == "송지안 👦🏻":
                        child_data["pin"] = "1003"
                    elif "pin" not in child_data:
                        child_data["pin"] = "0000"
                    if "goal_type" not in child_data:
                        child_data["goal_type"] = "A"
                    if "points" not in child_data:
                        child_data["points"] = 0
                    if "point_goal" not in child_data:
                        child_data["point_goal"] = 159000
                    if "future_reward_requests" not in child_data:
                        child_data["future_reward_requests"] = []
                    if "reward_minutes" not in child_data:
                        child_data["reward_minutes"] = 0
                    if "subjects_a" not in child_data:
                        child_data["subjects_a"] = child_data.pop("subjects", {})
                    if "subjects_b" not in child_data:
                        child_data["subjects_b"] = {}
                    if "pending_rewards" not in child_data:
                        child_data["pending_rewards"] = []
                    if "used_rewards_today" not in child_data:
                        child_data["used_rewards_today"] = []
                        
                    for subj, tasks in child_data["subjects_a"].items():
                        for task in tasks:
                            if "approved" not in task:
                                task["approved"] = task.get("completed", False)
                            if "reward_minutes" not in task:
                                task["reward_minutes"] = 5
                return data
        except Exception:
            # 손상된 파일을 호출 간 공유하는 기본 객체를 그대로 반환하면
            # 한 요청의 변경이 이후 요청에도 남을 수 있습니다.
            return deepcopy(DEFAULT_DATA)
    else:
        initial_data = deepcopy(DEFAULT_DATA)
        save_data(initial_data)
        return initial_data

def save_data(data):
    """데이터를 JSON 파일에 저장합니다."""
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
    except Exception as e:
        print(f"데이터 저장 실패: {e}")
        return False

def get_subjects(child_data, goal_type):
    key = "subjects_b" if goal_type == "B" else "subjects_a"
    return child_data.setdefault(key, {})

# FastAPI 인스턴스 생성
app = FastAPI(title="초등 스스로 다자녀 숙제방 API")
app.mount("/island-assets", StaticFiles(directory=Path(__file__).parent / "static"), name="island-assets")

# --- API 입출력 모델 선언 (Pydantic) ---
class PinVerifyRequest(BaseModel):
    pin: str

class ChildRequest(BaseModel):
    name: str

class ChildLoginRequest(BaseModel):
    child: str
    pin: str

class FutureRewardRequest(BaseModel):
    child: str
    request_type: str
    amount: int

class FutureRewardActionRequest(BaseModel):
    child: str
    index: int

class SubjectRequest(BaseModel):
    child: str
    name: str
    goal_type: str = "A"

class TaskAddRequest(BaseModel):
    child: str
    subject: str
    title: str
    reward_minutes: int = 5
    goal_type: str = "A"

class TaskActionRequest(BaseModel):
    child: str
    subject: str
    index: int
    goal_type: str = "A"
    admin_token: str = ""

class RewardUseRequest(BaseModel):
    child: str
    minutes: int
    name: str

class RewardActionRequest(BaseModel):
    child: str
    id: float

class RewardLogDeleteRequest(BaseModel):
    child: str
    timestamp: float
    admin_token: str

class RewardLogEditRequest(BaseModel):
    child: str
    timestamp: float
    name: str = Field(min_length=1, max_length=200)
    minutes: int = Field(strict=True)
    original_minutes: int
    original_name: str
    direction: int
    admin_token: str

ADMIN_SESSIONS = {}


class ParentPushDeviceRequest(BaseModel):
    admin_token: str
    subscription: parent_push.Subscription


class ParentPushRemoveRequest(BaseModel):
    admin_token: str
    endpoint: str = Field(max_length=2048)


def require_parent_session(token):
    if ADMIN_SESSIONS.get(token, 0) <= time.time():
        raise HTTPException(status_code=403, detail="엄빠 모드로 다시 로그인해 주세요.")


def reward_log_direction(log):
    if log.get("direction") in (1, -1):
        return log["direction"]
    if log.get("unit") == "points" or log.get("goal_type") == "B" or log.get("name", "").startswith("숙제 승인:"):
        return 1
    # Older time entries do not always distinguish adjustments from coupon use.
    return None

class RewardAdjustRequest(BaseModel):
    child: str
    minutes: int
    reason: str = "엄빠 수동 조정"
    goal_type: str = "A"


# --- HTML 반응형 싱글 파일 템플릿 (Tailwind + Vue.js 3 + SweetAlert2) ---
HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="ko">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta name="theme-color" content="#4b896e">
    <link rel="manifest" href="/island-assets/parent.webmanifest">
    <link rel="apple-touch-icon" href="/island-assets/parent-icon.png">
    <title>🌿 지유 & 지안의 스스로 숲</title>
    <!-- Tailwind CSS -->
    <script src="https://cdn.tailwindcss.com"></script>
    <!-- SweetAlert2 (예쁜 알림창) -->
    <script src="https://cdn.jsdelivr.net/npm/sweetalert2@11"></script>
    <!-- FontAwesome 이모티콘 -->
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <!-- Vue 3 CDN -->
    <script src="https://unpkg.com/vue@3/dist/vue.global.js"></script>
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Gaegu:wght@700&family=Nanum+Gothic:wght@400;700;800&display=swap');
        body {
            font-family: 'Nanum Gothic', sans-serif;
            background-color: #FFFDF9;
        }
        .kids-title {
            font-family: 'Gaegu', sans-serif;
        }
        .completed-task {
            text-decoration: line-through;
            color: #9CA3AF;
        }
        [v-cloak] { display: none; }
    </style>
    <link rel="stylesheet" href="/island-assets/island.css?v=3">
    <link rel="stylesheet" href="/island-assets/villagers.css?v=4">
    <link rel="stylesheet" href="/island-assets/journey.css?v=4">
    <link rel="stylesheet" href="/island-assets/home-desk.css?v=19">
    <script src="/island-assets/home-desk.js?v=20"></script>
</head>
<body class="min-h-screen pb-12 text-slate-800">

    <div id="app" v-cloak>
      <div class="forest-world" :class="{ 'sunset-island': sunsetMode, 'desk-full-screen': tabletMode && deskVisible && !isAuthenticated, 'desk-island-mode': tabletMode && (!deskVisible || isAuthenticated) }">
        <div v-if="celebrating" class="leaf-celebration" aria-hidden="true"><span v-for="n in 16" :key="n" :style="{ '--i': n }">{{ n % 3 === 0 ? '✦' : '🍃' }}</span></div>
        <template v-if="!isAuthenticated">
        <home-desk v-if="tabletMode && deskVisible" :children="childNames" :initial-child="selectedChild"
            @open-island="openIslandLogin"></home-desk>
        <section v-if="!tabletMode || !deskVisible" class="island-entry" :class="{ 'desk-island-entry': tabletMode }" id="island-entry">
            <div class="entry-landscape" aria-hidden="true"></div>
            <div class="entry-story">
                <span class="island-eyebrow">JIYU & JIAN · OUR LITTLE ISLAND</span>
                <div class="island-bunting" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i><i></i></div>
                <div class="wood-sign"><span>지유와 지안의</span><h1>스스로 숲</h1><span class="sign-leaf" aria-hidden="true">🌿</span></div>
                <p class="entry-tagline">작은 도전이 자라는<br><strong>우리들의 초록빛 섬.</strong></p>
                <p class="entry-caption">숙제 하나, 뿌듯함 하나.<br>오늘도 우리 같이 한 뼘 자라 볼까?</p>
                <div class="entry-friends">
                    <span class="villager isabelle entry-isabelle" aria-hidden="true"></span>
                    <div class="friend-dialog"><span class="speaker-label">여울의 환영 인사</span><p>기다리고 있었어!<br>오늘도 멋진 추억을 만들어 보자.</p><span class="dialog-dots" aria-hidden="true">● ● ●</span></div>
                    <span class="villager nook entry-nook" aria-hidden="true"></span>
                </div>
            </div>
            <div class="passport w-full max-w-md bg-white rounded-3xl border border-amber-100 shadow-xl p-6">
                <div class="passport-top"><span>🌿 섬 주민 안내소</span><span>WELCOME HOME</span></div>
                <div class="passport-seal" aria-hidden="true">ISLAND<br><b>✿</b><br>RESIDENT</div>
                <div class="welcome-mascot" aria-hidden="true">🍃</div>
                <h2 class="kids-title text-3xl text-center text-amber-600 mb-2">어서 와, 오늘의 주인공!</h2>
                <p class="text-center text-sm text-slate-500 mb-6">이름을 고르면 나만의 섬 여행이 시작돼요.</p>
                <div class="grid grid-cols-2 gap-3 mb-5">
                    <button v-for="childName in childNames" :key="childName" @click="selectedChild = childName"
                            class="resident-button p-4 rounded-2xl font-black text-sm transition-all" :aria-pressed="selectedChild === childName"
                            :class="selectedChild === childName ? 'bg-amber-400 text-slate-800 shadow-md scale-105' : 'bg-slate-100 text-slate-500 hover:bg-slate-200'">
                        <span class="resident-avatar villager" :class="villagerFor(childName).key" aria-hidden="true"></span>
                        {{ childName }}<span class="resident-friend-name">{{ villagerFor(childName).name }}{{ villagerFor(childName).key === 'raymond' ? '과' : '와' }} 함께</span><small>{{ selectedChild === childName ? '✓ 이 이름으로 여행할게요' : '나의 주민 여권 고르기' }}</small>
                    </button>
                    <button @click="switchToAdmin" class="col-span-2 p-4 rounded-2xl font-black text-sm bg-purple-100 text-purple-700 hover:bg-purple-200 transition-all">
                        {{ parentDoorLink ? '🔔 현관 기록 확인 · 부모님 로그인' : (parentRequestLink ? '🔔 받은 요청 확인 · 부모님 로그인' : '🏡 엄빠 안내소 · 부모님 로그인') }}
                    </button>
                </div>
                <label for="island-pin" class="pin-label">주민 비밀번호</label>
                <input id="island-pin" v-model="loginPin" @keyup.enter="loginChild" type="password" inputmode="numeric" autocomplete="current-password" maxlength="4" placeholder="비밀번호 4자리"
                       class="w-full border border-slate-200 rounded-xl px-4 py-3 text-center tracking-[0.5em] mb-3">
                <button @click="loginChild" class="w-full bg-amber-500 hover:bg-amber-600 text-white font-black py-3 rounded-xl">
                    나의 섬으로 출발! &nbsp; →
                </button>
                <p class="passport-footnote">🌼 잘하는 것보다, 스스로 해보는 게 멋진 거야.</p>
            </div>
            <span class="entry-footer">OUR COZY LITTLE FOREST · 오늘도 만나서 반가워</span>
        </section>
        </template>

        <section v-else-if="showGoalChooser" class="goal-chooser min-h-screen flex items-center justify-center px-4 bg-gradient-to-br from-amber-50 to-sky-50">
            <div class="w-full max-w-2xl">
                <p class="island-eyebrow text-center">YOUR ISLAND, YOUR ADVENTURE</p>
                <h2 class="kids-title text-center text-2xl font-black text-slate-700 mb-2">{{ selectedChild }}의 작은 섬</h2>
                <p class="text-center text-sm text-slate-500 mb-6">오늘은 어디에서 멋진 일을 해볼까?</p>
                <div class="island-map"><img src="/island-assets/little-island.png" alt="학교와 사과나무 정원이 있는 우리들의 작은 섬" width="1536" height="1024"><span class="map-label map-school">배움의 숲</span><span class="map-label map-garden">꿈꾸는 정원</span><span class="map-compass" aria-hidden="true">N<br>✧</span></div>
                <div class="grid grid-cols-1 md:grid-cols-2 gap-5">
                    <button @click="enterGoal('A')" class="text-left bg-white border-2 border-amber-200 hover:border-amber-500 rounded-3xl p-6 shadow-md transition-all">
                        <span class="destination-art meadow" aria-hidden="true"><span class="villager isabelle"></span><span class="destination-number">01</span><span class="destination-prop">📚</span></span>
                        <h3 class="text-xl font-black text-amber-700 mt-3">🌿 배움의 숲 <small>· A형 목표</small></h3>
                        <p class="text-sm text-slate-500 mt-2">스스로 숙제방<br>숙제를 완료하고 자유 시간을 모아요.</p>
                    </button>
                    <button @click="enterGoal('B')" class="text-left bg-white border-2 border-sky-200 hover:border-sky-500 rounded-3xl p-6 shadow-md transition-all">
                        <span class="destination-art orchard" aria-hidden="true"><span class="villager nook"></span><span class="destination-number">02</span><span class="destination-prop">🌱</span></span>
                        <h3 class="text-xl font-black text-sky-700 mt-3">🌱 꿈꾸는 정원 <small>· B형 목표</small></h3>
                        <p class="text-sm text-slate-500 mt-2">내 미래투자<br>나와 가족을 위한 일을 포인트로 모아요.</p>
                    </button>
                </div>
                <button @click="goHome" class="chooser-back">← 주민 선택으로 돌아가기</button>
            </div>
        </section>

        <div v-else class="island-dashboard">
        <!-- 1. 상단 헤더 -->
        <header class="bg-white border-b border-amber-100 shadow-sm sticky top-0 z-50 px-4 py-3">
            <div class="max-w-4xl mx-auto flex justify-between items-center">
                <h1 class="text-xl md:text-2xl font-black text-amber-600 flex items-center gap-2 kids-title">
                    <span v-if="currentGoalType === 'A'">🌿 스스로 숲 · 숙제방</span>
                    <span v-else>🌱 스스로 숲 · 꿈꾸는 정원</span>
                </h1>
                
                <div class="flex items-center gap-2 ml-4 flex-wrap justify-end">
                    <!-- 현재 모드 표시 뱃지 -->
                    <span class="text-xs md:text-sm font-bold px-3 py-1.5 rounded-full shadow-inner animate-pulse"
                          :class="isAdmin ? 'bg-purple-100 text-purple-700' : 'bg-sky-100 text-sky-700'">
                        {{ isAdmin ? '👨‍👩‍👧‍👦 엄빠 모드' : '🧒 아이들 모드' }}
                    </span>
                    
                    <!-- 모드 토글 버튼 -->
                    <button v-if="!isAdmin" @click="switchToAdmin" class="bg-purple-500 hover:bg-purple-600 active:scale-95 transition-all text-white font-bold text-xs md:text-sm px-3 py-2 rounded-full shadow-md flex items-center gap-1">
                        <i class="fa-solid fa-lock"></i> 엄빠 로그인
                    </button>
                    <button v-else @click="switchToKids" class="bg-sky-500 hover:bg-sky-600 active:scale-95 transition-all text-white font-bold text-xs md:text-sm px-3 py-2 rounded-full shadow-md flex items-center gap-1">
                        <i class="fa-solid fa-child"></i> 아이들 모드로
                    </button>
                    <button v-if="isAdmin" @click="openParentRequests" class="rounded-full bg-amber-100 px-3 py-2 text-xs font-bold text-amber-800" aria-live="polite">
                        🔔 {{ pendingParentCount ? '승인 대기 ' + pendingParentCount + '건' : '요청 알림' }}
                    </button>
                    <button v-if="isAdmin" @click="openHomeDesk" class="rounded-full bg-emerald-100 px-3 py-2 text-xs font-bold text-emerald-800">🏡 현관·일정</button>
                    <button @click="goHome" class="bg-slate-100 hover:bg-slate-200 text-slate-600 font-bold text-xs md:text-sm px-3 py-2 rounded-full shadow-sm">
                        처음 화면
                    </button>
                    <button @click="toggleSunset" class="ambience-button" :aria-pressed="sunsetMode" :aria-label="sunsetMode ? '햇살 분위기로 바꾸기' : '노을빛 분위기로 바꾸기'">{{ sunsetMode ? '☀️ 햇살' : '🌅 노을빛' }}</button>
                    <button v-if="tabletMode" type="button" class="desk-header-return" @click="returnToDoor">🏡 우리 집 현관</button>
                </div>
            </div>
        </header>

        <goal-navigation v-if="!isAdmin" :goal="currentGoalType" @switch-goal="switchGoal"></goal-navigation>
        <Transition :name="goalSlideName" mode="out-in">
        <main :key="isAdmin ? 'parent' : currentGoalType" class="max-w-4xl mx-auto px-4 mt-4">
            <home-desk v-if="isAdmin && showHomeDesk" :children="childList" :initial-child="selectedChild" :admin-token="adminToken" @close="showHomeDesk = false"></home-desk>
            <section class="island-hero">
                <div class="hero-copy"><span class="island-eyebrow">{{ islandDate }} · 나의 작은 성장 여행</span>
                    <h2 class="kids-title">{{ selectedChild.replace(/[^가-힣a-zA-Z0-9 ]/g, '').trim() || '우리 가족' }},<br>오늘도 한 뼘 자라볼까?</h2>
                    <p>{{ currentGoalType === 'A' ? '작은 숙제 하나가 모여, 신나는 자유 시간이 돼요.' : '나와 가족을 위한 작은 실천, 커다란 꿈의 씨앗이 돼요.' }}</p>
                    <span class="hero-ticket">🍃 서두르지 않아도 괜찮아. 하나씩 해보자!</span>
                </div>
                <div class="hero-stamp" aria-hidden="true">우리들의<br><strong>작은 섬</strong><br>🌴</div>
                <button class="hero-villager" :class="{ 'friend-reacting': villagerReacting }" @click="greetVillager" :aria-label="activeVillager.name + '에게 인사하기'">
                    <span class="villager-speech" v-if="villagerReacting" role="status">{{ villagerGreeting }}</span>
                    <span class="villager-motion" :key="selectedChild + '-' + villagerReactionId" aria-hidden="true"><span class="villager" :class="activeVillager.key"></span></span>
                    <span v-if="villagerReacting" class="friend-hearts" :key="villagerReactionId" aria-hidden="true"><i>♡</i><i>✦</i><i>♪</i></span>
                    <span class="villager-name">{{ activeVillager.name }} · 나의 섬 친구</span><span class="hero-villager-hint">톡 눌러 인사해요</span>
                </button>
            </section>
            <section class="villager-message" aria-label="섬 친구의 응원">
                <button class="guide-character" @click="nextGreeting" aria-label="여울에게 다음 응원 듣기"><span class="villager isabelle" aria-hidden="true"></span><span class="tap-spark" aria-hidden="true">✦</span></button>
                <div class="message-paper"><span class="speaker-label">여울 · 섬 안내소</span><p aria-live="polite">{{ guideGreetings[greetingIndex] }}</p><span class="message-hint">친구를 톡 누르면, 다른 응원을 들려줘요.</span><button @click="nextGreeting" aria-label="다음 응원" class="next-dialog">▼</button></div>
                <span class="tiny-flower" aria-hidden="true">✿</span>
            </section>
            <section class="forest-progress" aria-label="현재 목표 진행 상황">
                <div class="forest-guide" aria-hidden="true">{{ taskProgress === 100 ? '🌳' : '🌱' }}</div>
                <div class="progress-copy"><h3>{{ forestMessage }}</h3><p>등록된 도전 {{ forestTasks.length }}개 중 {{ finishedTasks }}개 완료 신청 · {{ approvedTasks }}개 승인</p>
                    <div class="forest-track" role="progressbar" :aria-valuenow="taskProgress" aria-valuemin="0" aria-valuemax="100" aria-label="완료 신청 비율"><span :style="{ width: taskProgress + '%' }"></span></div>
                </div><strong class="progress-number">{{ taskProgress }}<small>%</small></strong>
            </section>
            
            <goal-navigation v-if="isAdmin" class="parent-goal-navigation"
                :goal="currentGoalType" @switch-goal="switchGoal"></goal-navigation>
            <!-- 🧑‍🤝‍🧑 아이 선택 탭 -->
            <section class="mb-6 flex flex-wrap items-center justify-between gap-4 bg-white p-3 rounded-2xl border border-slate-100 shadow-sm">
                <div class="flex items-center gap-1.5 overflow-x-auto pb-1 md:pb-0">
                    <span class="text-xs font-bold text-slate-400 mr-1 flex-shrink-0"><i class="fa-solid fa-users"></i> 섬 주민 :</span>
                    <button v-for="childName in childList" :key="childName" 
                            @click="selectChild(childName)"
                            class="px-4 py-2 rounded-full font-black text-xs md:text-sm transition-all duration-300"
                            :class="selectedChild === childName ? 'bg-amber-400 text-slate-800 scale-105 shadow-md' : 'bg-slate-100 text-slate-500 hover:bg-slate-200'">
                        {{ childName }}
                    </button>
                </div>
                
                <!-- 엄빠용 아이 관리 메뉴 -->
                <div v-if="isAdmin" class="flex gap-2 flex-wrap">
                    <button @click="addChild" class="bg-emerald-100 hover:bg-emerald-200 text-emerald-700 font-bold text-xs px-3 py-2 rounded-xl transition-all flex items-center gap-1">
                        <i class="fa-solid fa-user-plus"></i> 아이 추가
                    </button>
                    <button @click="deleteChild" class="bg-rose-100 hover:bg-rose-200 text-rose-700 font-bold text-xs px-3 py-2 rounded-xl transition-all flex items-center gap-1">
                        <i class="fa-solid fa-user-minus"></i> 아이 삭제
                    </button>
                    <button @click="deductReward" class="bg-rose-100 hover:bg-rose-200 text-rose-700 font-bold text-xs px-3 py-2 rounded-xl transition-all flex items-center gap-1">
                        <i class="fa-solid fa-circle-minus text-rose-600"></i> {{ currentGoalType === 'B' ? '수동 포인트 차감(-)' : '수동 시간 차감(-)' }}
                    </button>
                    <button @click="adjustReward" class="bg-amber-100 hover:bg-amber-200 text-amber-700 font-bold text-xs px-3 py-2 rounded-xl transition-all flex items-center gap-1">
                        <i class="fa-solid fa-clock-rotate-left"></i> {{ currentGoalType === 'B' ? '보상 포인트 조정' : '보상 시간 조정' }}
                    </button>
                </div>
            </section>

            <!-- 🎁 선택된 아이의 내가 모은 자유 시간 현황 패널 -->
            <section v-if="currentGoalType === 'A'" class="reward-wallet bg-gradient-to-r from-amber-100 to-yellow-50 border-2 border-amber-200 rounded-3xl p-4 md:p-6 shadow-md mb-6 relative overflow-hidden">
                <div class="wallet-friend" aria-hidden="true"><span class="villager nook"></span><span>너굴의 보상 상점</span></div>
                <div class="absolute -right-6 -bottom-6 text-amber-200 opacity-40 text-8xl pointer-events-none">
                    <i class="fa-solid fa-gift"></i>
                </div>
                
                <div class="flex flex-col md:flex-row md:items-center justify-between gap-4">
                    <div>
                        <h2 class="text-amber-800 font-extrabold text-sm md:text-base flex items-center gap-1.5">
                            <i class="fa-solid fa-ribbon text-rose-500"></i> {{ selectedChild }}의 자유 시간 주머니
                        </h2>
                        <div class="text-3xl md:text-4xl font-black text-amber-600 mt-1 kids-title">
                            ⏰ {{ activeChildData.reward_minutes }} 분
                            <!-- 사용 대기 알림 뱃지 -->
                            <span v-if="activeChildData.pending_rewards.length > 0" class="text-xs bg-rose-100 border border-rose-300 text-rose-600 font-bold px-2 py-1 rounded-lg ml-2 animate-bounce inline-block align-middle">
                                🔔 허락 대기중 {{ totalPendingMinutes }}분
                            </span>
                        </div>
                        <!-- 상시 노출되는 수동 시간 차감/추가 버튼 (아이들 모드에서도 누르면 PIN 확인 후 바로 작동) -->
                    </div>
                    
                    <div class="bg-white/80 backdrop-blur-sm rounded-2xl p-3 border border-amber-200/50">
                        <p class="text-xs font-bold text-slate-500 mb-2 flex items-center gap-1 justify-end">
                            <i class="fa-solid fa-ticket-simple text-amber-500"></i> 시간 쿠폰 신청하기
                        </p>
                        <div class="flex flex-wrap gap-2 justify-end">
                            <button @click="requestGameReward" class="bg-rose-400 hover:bg-rose-500 text-white font-bold text-xs px-3 py-2 rounded-xl active:scale-95 transition-all shadow-sm">
                                🎮 게임 요청
                            </button>
                            <button @click="requestUseReward(5, '영상보기 📺')" class="bg-indigo-400 hover:bg-indigo-500 text-white font-bold text-xs px-3 py-2 rounded-xl active:scale-95 transition-all shadow-sm">
                                📺 영상 5분
                            </button>
                            <button @click="requestCustomReward" class="bg-slate-500 hover:bg-slate-600 text-white font-bold text-xs px-3 py-2 rounded-xl active:scale-95 transition-all shadow-sm">
                                ⚙️ 직접 입력
                            </button>
                        </div>
                    </div>
                </div>
            </section>

            <section v-if="currentGoalType === 'B'" class="reward-wallet bg-gradient-to-r from-sky-100 to-emerald-50 border-2 border-sky-200 rounded-3xl p-4 md:p-6 shadow-md mb-6 relative overflow-hidden">
                <div class="wallet-friend" aria-hidden="true"><span class="villager nook"></span><span>너굴의 꿈 저금통</span></div>
                <div class="flex flex-col md:flex-row md:items-center justify-between gap-4">
                    <div>
                        <h2 class="text-sky-800 font-extrabold text-sm md:text-base flex items-center gap-1.5">
                            <i class="fa-solid fa-rocket text-sky-500"></i> 내 미래투자 포인트
                        </h2>
                        <div class="text-3xl md:text-4xl font-black text-sky-600 mt-1 kids-title">
                            ⭐ {{ currentPoints.toLocaleString() }} P
                        </div>
                        <p class="text-xs text-slate-500 mt-1">최종 목표 {{ pointGoal.toLocaleString() }} 포인트</p>
                    </div>
                    <div class="w-full md:w-1/2">
                        <div class="flex justify-between text-xs font-bold text-slate-500 mb-1">
                            <span>목표 달성률</span><span>{{ pointProgress }}%</span>
                        </div>
                        <div class="h-4 bg-white rounded-full overflow-hidden border border-sky-200" role="progressbar" :aria-valuenow="pointProgress" aria-valuemin="0" aria-valuemax="100" aria-label="미래투자 목표 달성률">
                            <div class="h-full bg-sky-500 transition-all" :style="{ width: pointProgress + '%' }"></div>
                        </div>
                        <div class="goal-remaining" :class="{ 'goal-reached': remainingPoints === 0 }" role="status" aria-live="polite" aria-atomic="true">
                            <span class="goal-remaining-icon" aria-hidden="true">{{ remainingPoints === 0 ? '🎉' : '🌱' }}</span>
                            <div><span class="goal-remaining-label">{{ remainingPoints === 0 ? '목표를 달성했어요!' : '목표까지 남은 포인트' }}</span><strong>{{ remainingPoints.toLocaleString() }}<small> 포인트</small></strong></div>
                            <span v-if="remainingPoints === 0" class="goal-complete-stamp">참 잘했어요!</span>
                        </div>
                        <p class="text-xs text-slate-500 mt-2">나중에 현금이나 주식으로 바꿔 달라고 요청할 수 있어요.</p>
                        <div class="flex flex-wrap gap-2 mt-3">
                            <button @click="requestFutureReward('현금')" class="bg-emerald-500 hover:bg-emerald-600 text-white font-bold text-xs px-3 py-2 rounded-xl">💵 현금 요청</button>
                            <button @click="requestFutureReward('주식')" class="bg-indigo-500 hover:bg-indigo-600 text-white font-bold text-xs px-3 py-2 rounded-xl">📈 주식 요청</button>
                            <button v-if="isAdmin" @click="addSubjectFor('B')" class="bg-sky-500 hover:bg-sky-600 text-white font-bold text-xs px-3 py-2 rounded-xl">➕ 투자 항목 추가</button>
                        </div>
                    </div>
                </div>
            </section>

            <!-- 🔔 2-1. 통합 숙제 완료 승인 대기 목록 (엄빠 모드일 때 최상단에 일괄 표시!) -->
            <section v-if="isAdmin" id="parent-requests" tabindex="-1" class="mb-6 rounded-3xl border border-amber-200 bg-amber-50 p-4 md:p-5" style="scroll-margin-top: 160px">
                <h2 class="text-lg font-bold">🔔 엄빠 안내소 · 승인 대기</h2>
                <p class="mt-1 text-sm" role="status">{{ pendingParentCount ? '확인할 요청 ' + pendingParentCount + '건' : '지금은 확인할 요청이 없어요.' }}</p>
                <button type="button" @click="toggleParentPush" :disabled="pushBusy || pushState !== 'ready'" class="mt-3 rounded-xl bg-emerald-500 px-4 py-3 text-sm font-bold text-white disabled:opacity-50">
                    {{ pushEnabled ? '이 휴대폰 알림 끄기' : '이 휴대폰 알림 켜기' }}
                </button>
                <p class="mt-2 text-xs text-slate-600" role="status">{{ pushHelp }}</p>
            </section>
            <section v-if="isAdmin && allPendingHomeworkTasks.length > 0" class="bg-amber-50 border border-amber-300 rounded-3xl p-4 shadow-sm mb-6">
                <h3 class="font-bold text-amber-800 text-sm md:text-base flex items-center gap-1.5 mb-3">
                    <i class="fa-solid fa-bell text-amber-600 animate-bounce"></i> 
                    📢 아이들이 숙제를 마쳤어요! 완료 승인을 해주세요!
                </h3>
                
                <div class="space-y-2">
                    <div v-for="item in allPendingHomeworkTasks" :key="item.child + '-' + item.subject + '-' + item.index" class="approval-row flex items-center justify-between bg-white p-3 rounded-2xl border border-amber-100 shadow-sm">
                        <div class="approval-details flex items-center gap-2 text-xs md:text-sm font-semibold text-slate-700">
                            <span class="bg-purple-100 text-purple-800 px-2 py-0.5 rounded-lg text-[10px] font-black">{{ item.child }}</span>
                            <span class="bg-amber-100 text-amber-800 px-2 py-0.5 rounded-lg text-[10px] font-black">{{ item.subject }}</span>
                            <span class="truncate max-w-[150px] md:max-w-none">{{ item.title }}</span>
                            <span class="text-[10px] text-emerald-600 font-extrabold bg-emerald-50 border border-emerald-100 px-1.5 py-0.5 rounded-md flex-shrink-0">+{{ item.reward_minutes }}분</span>
                            <small class="request-time">요청 {{ formatEventTime(item.requested_at) }}</small>
                        </div>
                        
                        <button @click="approveTask(item.child, item.subject, item.index, item.goal_type)" class="bg-emerald-500 hover:bg-emerald-600 text-white font-extrabold text-xs px-3 py-1.5 rounded-full active:scale-95 transition-all shadow-sm flex-shrink-0">
                            승인 👍
                        </button>
                    </div>
                </div>
            </section>

            <section v-if="isAdmin && allPendingInvestmentTasks.length > 0" class="bg-sky-50 border border-sky-300 rounded-3xl p-4 shadow-sm mb-6">
                <h3 class="font-bold text-sky-800 text-sm md:text-base flex items-center gap-1.5 mb-3">
                    <i class="fa-solid fa-rocket text-sky-600 animate-bounce"></i>
                    📈 미래투자 항목을 완료했어요! 승인을 해주세요!
                </h3>
                <div class="space-y-2">
                    <div v-for="item in allPendingInvestmentTasks" :key="item.child + '-' + item.subject + '-' + item.index" class="approval-row flex items-center justify-between bg-white p-3 rounded-2xl border border-sky-100 shadow-sm">
                        <div class="approval-details flex items-center gap-2 text-xs md:text-sm font-semibold text-slate-700">
                            <span class="bg-purple-100 text-purple-800 px-2 py-0.5 rounded-lg text-[10px] font-black">{{ item.child }}</span>
                            <span class="bg-sky-100 text-sky-700 px-2 py-0.5 rounded-lg text-[10px] font-black">{{ item.subject }}</span>
                            <span class="truncate max-w-[150px] md:max-w-none">{{ item.title }}</span>
                            <span class="text-[10px] text-sky-600 font-extrabold bg-sky-50 border border-sky-100 px-1.5 py-0.5 rounded-md flex-shrink-0">+{{ item.reward_minutes }}P</span>
                            <small class="request-time">요청 {{ formatEventTime(item.requested_at) }}</small>
                        </div>
                        <button @click="approveTask(item.child, item.subject, item.index, 'B')" class="bg-sky-500 hover:bg-sky-600 text-white font-extrabold text-xs px-3 py-1.5 rounded-full active:scale-95 transition-all shadow-sm flex-shrink-0">
                            포인트 승인 👍
                        </button>
                    </div>
                </div>
            </section>

            <!-- 🎫 3. 통합 시간 사용 신청 대기 목록 (모든 아이들의 대기 중인 사용 요청들을 한눈에 일괄 처리) -->
            <section v-if="allPendingRewards.length > 0" class="bg-rose-50/70 border border-rose-200 rounded-3xl p-4 shadow-sm mb-6">
                <h3 class="font-bold text-rose-800 text-sm md:text-base flex items-center gap-1.5 mb-3">
                    <i class="fa-solid fa-hourglass-start animate-spin"></i> 
                    {{ isAdmin ? '📢 아이들이 시간 쿠폰을 허락해 달래요!' : '🎫 쿠폰 사용 승인을 기다리고 있는 대기열' }}
                </h3>
                
                <div class="space-y-2">
                    <div v-for="item in allPendingRewards" :key="item.child + '-' + item.id" class="approval-row flex items-center justify-between bg-white p-3 rounded-2xl border border-rose-100 shadow-sm">
                        <div class="approval-details flex items-center gap-2 text-xs md:text-sm font-semibold text-slate-700">
                            <span class="bg-purple-100 text-purple-800 px-2 py-0.5 rounded-lg text-[10px] font-black">{{ item.child }}</span>
                            <span class="bg-rose-100 text-rose-600 px-2 py-0.5 rounded-lg text-[10px] font-black">{{ item.minutes }}분</span>
                            <span>{{ item.name }}</span>
                            <small class="request-time">요청 {{ formatEventTime(item.requested_at || item.id) }}</small>
                        </div>
                        
                        <div class="flex items-center gap-2">
                            <!-- 엄빠 모드일 때만 허락/반려 제어 가능 -->
                            <div v-if="isAdmin" class="flex gap-1">
                                <button @click="approveRewardUse(item.child, item.id)" class="bg-emerald-500 hover:bg-emerald-600 text-white font-extrabold text-xs px-3 py-1.5 rounded-full active:scale-95 transition-all">
                                    허락 👍
                                </button>
                                <button @click="rejectRewardUse(item.child, item.id)" class="bg-rose-500 hover:bg-rose-600 text-white font-extrabold text-xs px-3 py-1.5 rounded-full active:scale-95 transition-all">
                                    거절 ❌
                                </button>
                            </div>
                            <!-- 아이들 모드일 때 대기 문구 -->
                            <span v-else class="text-xs text-rose-500 font-bold bg-rose-50 px-2.5 py-1 rounded-full border border-rose-100">
                                허락 대기중 ⏳
                            </span>
                        </div>
                    </div>
                </div>
            </section>

            <section v-if="isAdmin && allFutureRewardRequests.length > 0" class="bg-sky-50 border border-sky-200 rounded-3xl p-4 shadow-sm mb-6">
                <h3 class="font-bold text-sky-800 text-sm md:text-base flex items-center gap-1.5 mb-3">
                    <i class="fa-solid fa-chart-line"></i> 미래투자 현금·주식 요청
                </h3>
                <div class="space-y-2">
                    <div v-for="item in allFutureRewardRequests" :key="item.child + '-' + item.time + '-' + item.type" class="flex flex-wrap items-center justify-between gap-2 bg-white p-3 rounded-2xl border border-sky-100 shadow-sm">
                        <div class="flex flex-wrap items-center gap-2 text-xs md:text-sm font-semibold text-slate-700">
                            <span class="bg-purple-100 text-purple-800 px-2 py-0.5 rounded-lg text-[10px] font-black">{{ item.child }}</span>
                            <span class="bg-sky-100 text-sky-700 px-2 py-0.5 rounded-lg text-[10px] font-black">{{ item.type }}</span>
                            <span>{{ item.points.toLocaleString() }}P</span>
                            <span class="text-emerald-700">{{ item.amount > 0 ? item.amount.toLocaleString() + '원' : '금액 미입력' }}</span>
                            <span :class="item.status === 'approved' ? 'text-emerald-600' : 'text-amber-600'">{{ item.status === 'approved' ? '지급 완료' : '승인 대기' }}</span>
                        </div>
                        <div class="flex items-center gap-2">
                            <span class="request-time">요청 {{ formatEventTime(item.requested_at, item.time) }}<br v-if="item.status === 'approved'"><template v-if="item.status === 'approved'">승인 {{ formatEventTime(item.approved_at, item.approved_time) }}</template></span>
                            <button v-if="isAdmin && item.status !== 'approved'" @click="approveFutureReward(item.child, item.index)" class="bg-emerald-500 hover:bg-emerald-600 text-white font-bold text-[10px] px-2.5 py-1.5 rounded-full">승인 및 지급</button>
                            <button v-if="isAdmin && item.status !== 'approved'" @click="rejectFutureReward(item.child, item.index)" class="bg-rose-500 hover:bg-rose-600 text-white font-bold text-[10px] px-2.5 py-1.5 rounded-full">거절</button>
                        </div>
                    </div>
                </div>
            </section>

            <!-- 4. 🛠️ 엄빠 전용 관리 메뉴 -->
            <section v-if="isAdmin" class="bg-purple-50 border-2 border-purple-100 rounded-3xl p-4 shadow-sm mb-6 flex flex-col md:flex-row md:items-center justify-between gap-4">
                <div class="flex items-center gap-2">
                    <span class="bg-purple-500 text-white p-2 rounded-full"><i class="fa-solid fa-toolbox"></i></span>
                    <div>
                        <h3 class="font-bold text-purple-900 text-sm md:text-base">🏡 엄빠 안내소 · 도전 관리</h3>
                        <p class="text-xs text-purple-600">과목 생성과 숙제 추가, 완료 승인을 조율합니다.</p>
                    </div>
                </div>
                <div class="flex flex-wrap gap-2 self-start md:self-auto">
                    <button @click="addSubjectFor('A')" class="bg-amber-500 hover:bg-amber-600 active:scale-95 transition-all text-white font-bold text-xs md:text-sm px-4 py-2.5 rounded-full shadow-md flex items-center gap-1.5">
                        <i class="fa-solid fa-book"></i> 숙제방 과목 추가
                    </button>
                    <button @click="addSubjectFor('B')" class="bg-sky-600 hover:bg-sky-700 active:scale-95 transition-all text-white font-bold text-xs md:text-sm px-4 py-2.5 rounded-full shadow-md flex items-center gap-1.5">
                        <i class="fa-solid fa-rocket"></i> 미래투자 항목 추가
                    </button>
                </div>
            </section>

            <!-- 5. 📚 [ 선택된 아이 ] 의 과목별 숙제 카드 리스트 -->
            <div class="board-heading"><div><span class="island-eyebrow">MY LITTLE QUESTS</span><h2 class="kids-title">{{ currentGoalType === 'A' ? '📌 오늘의 도전 게시판' : '🌷 나의 꿈 키우기' }}</h2></div><span>하나씩, 차근차근!</span></div>
            <section v-if="forestTasks.length === 0 && Object.keys(activeSubjects).length === 0" class="forest-empty"><span aria-hidden="true">🏕️</span><h3>새로운 모험을 기다리고 있어요</h3><p>엄빠 안내소에서 {{ currentGoalType === 'A' ? '과목' : '투자 항목' }}을 추가하면, 나만의 도전 게시판이 생겨요.</p></section>
            <section class="quest-board grid grid-cols-1 md:grid-cols-2 gap-4">
                <div v-for="(tasks, subjName, index) in boardSubjects" :key="subjName" class="quest-card bg-white rounded-3xl border border-slate-100 shadow-sm overflow-hidden flex flex-col justify-between">
                    <div class="p-4 border-b flex items-center justify-between" :class="getHeaderStyle(index)">
                        <div class="flex items-center gap-1 font-black text-sm md:text-base">
                            <span class="subject-sticker" aria-hidden="true">{{ subjectSticker(subjName) }}</span><span>{{ subjName }}</span>
                            <!-- 남은 숙제 개수 -->
                            <span v-if="getPendingCount(tasks) > 0" class="bg-rose-500 text-white text-[10px] font-black px-2 py-0.5 rounded-full ml-1">
                                {{ getPendingCount(tasks) }}
                            </span>
                            <span v-else class="bg-emerald-500 text-white text-[10px] font-black px-2 py-0.5 rounded-full ml-1">
                                완료! 🎉
                            </span>
                        </div>
                        <div class="flex gap-1.5">
                            <!-- 과목 삭제는 엄빠 전용 -->
                            <button v-if="isAdmin" @click="deleteSubject(subjName)" :aria-label="subjName + ' 과목 삭제'" class="text-slate-400 hover:text-rose-600 p-1 text-xs transition-all" title="과목 삭제">
                                <i class="fa-solid fa-trash-can"></i>
                            </button>
                            <!-- 숙제 추가는 아이들도 상시 추가 가능! -->
                            <button @click="addTask(subjName)" class="font-bold text-xs px-2.5 py-1 rounded-full transition-all flex items-center gap-0.5" :class="getBtnStyle(index)">
                                <i class="fa-solid fa-plus"></i> 숙제 추가
                            </button>
                        </div>
                    </div>

                    <!-- 숙제 리스트 바디 -->
                    <div class="p-4 space-y-2 flex-grow">
                        <p v-if="tasks.length === 0" class="text-xs text-slate-400 italic py-4 text-center">
                            {{ activeSubjects[subjName].length ? '모든 도전이 승인됐어요! 보상 여행 일지에서 추억을 확인해요. 🌿' : '등록된 도전이 없어요. 위의 [+ 숙제 추가] 버튼을 눌러보세요! 😊' }}
                        </p>
                        <div v-else v-for="task in tasks" :key="task.sourceIndex" class="quest-task flex items-center justify-between p-2 hover:bg-slate-50 rounded-2xl transition-all">
                            <div class="flex items-center gap-2 max-w-[70%]">
                                <i v-if="task.completed && task.approved" class="fa-solid fa-circle-check text-emerald-500"></i>
                                <i v-else-if="task.completed && !task.approved" class="fa-solid fa-hourglass-half text-amber-500 animate-spin"></i>
                                <i v-else class="fa-regular fa-star text-amber-400"></i>
                                
                                <span class="text-xs md:text-sm break-all font-semibold" :class="getTaskTextClass(task)">
                                    {{ task.title }}
                                    <span class="text-[9px] text-emerald-600 font-extrabold bg-emerald-50 border border-emerald-100 px-1.5 py-0.5 rounded-md ml-1">+{{ task.reward_minutes }}{{ currentGoalType === 'B' ? 'P' : '분' }}</span>
                                    <small v-if="task.completed" class="task-request-time">요청 {{ formatEventTime(task.requested_at) }}</small>
                                </span>
                            </div>
                            
                            <div class="flex items-center gap-1">
                                <!-- 1. 완료 신청 체크 -->
                                <button v-if="!task.completed" @click="completeTask(subjName, task.sourceIndex)" class="bg-amber-400 hover:bg-amber-500 text-slate-800 font-extrabold text-[11px] px-2.5 py-1 rounded-full shadow-sm active:scale-95 transition-all">
                                    완료 🌟
                                </button>
                                <span v-if="!isAdmin && task.completed && !task.approved" class="text-[10px] text-amber-600 font-bold bg-amber-50 border border-amber-100 px-2 py-0.5 rounded-full">
                                    승인 대기⏳
                                </span>
                                
                                <!-- 2. 엄빠 모드: 완료 최종 승인 -->
                                <button v-if="isAdmin && task.completed && !task.approved" @click="approveTask(selectedChild, subjName, task.sourceIndex)" class="bg-emerald-500 hover:bg-emerald-600 text-white font-extrabold text-[11px] px-2.5 py-1 rounded-full shadow-sm active:scale-95 transition-all">
                                    승인 👍
                                </button>
                                
                                <!-- 3. 엄빠 모드: 개별 삭제 -->
                            <button @click="deleteTask(subjName, task.sourceIndex)" :aria-label="task.title + ' 삭제'" class="text-slate-300 hover:text-rose-500 p-1 text-xs transition-all">
                                    <i class="fa-solid fa-trash-can"></i>
                                </button>
                            </div>
                        </div>
                    </div>
                </div>
            </section>

            <!-- 📅 6. 선택된 아이의 최근 보상 사용 기록 -->
            <section class="travel-journal mt-6 bg-white border border-slate-100 rounded-3xl p-4 md:p-6 shadow-sm">
                <h3 class="font-extrabold text-slate-700 text-sm md:text-base flex items-center gap-2 mb-3">
                    <i class="fa-solid fa-calendar-day text-amber-500"></i>
                    📔 {{ selectedChild }}의 보상 여행 일지
                </h3>
                
                <p class="journal-caption">최근 7일의 추억을 먼저 보여드려요. 오래된 기록도 모두 보관되어 있어요.</p>
                <section v-for="group in journalGroups" :key="group.key" class="journal-group">
                    <h4 v-if="group.key === 'recent'" class="journal-period">최근 7일 <span>{{ group.total }}건</span></h4>
                    <button v-else class="journal-month-toggle" @click="toggleJournalMonth(group.key)" :aria-expanded="!!journalMonthLimits[group.key]" :aria-controls="'journal-' + group.key">
                        <span>📆 {{ group.label }} <small>{{ group.total }}건</small></span><span aria-hidden="true">{{ journalMonthLimits[group.key] ? '−' : '+' }}</span>
                    </button>
                    <div v-if="group.key === 'recent' || journalMonthLimits[group.key]" :id="'journal-' + group.key">
                    <p v-if="group.logs.length === 0" class="journal-empty">최근 7일 동안의 기록이 없어요. 새로운 도전으로 추억을 만들어 볼까요? 🌱</p>
                    <div v-else class="relative border-l border-amber-200 ml-3.5 space-y-4">
                    <div v-for="log in group.logs" :key="log.journalKey" class="relative pl-6">
                        <!-- 타임라인 아이콘 지점 -->
                        <div class="absolute -left-2 top-1.5 w-4.5 h-4.5 rounded-full bg-amber-400 border-2 border-white flex items-center justify-center">
                            <i class="fa-solid fa-check text-[7px] text-white"></i>
                        </div>
                        
                        <div class="journal-event-times">
                            <template v-if="isApprovalLog(log)"><span>요청 <time>{{ formatEventTime(log.requested_at) }}</time></span><span>승인 <time>{{ formatEventTime(log.approved_at || log.timestamp, log.time) }}</time></span></template>
                            <span v-else>기록 <time>{{ formatEventTime(log.timestamp, log.time) }}</time></span>
                        </div>
                        <div class="journal-row text-xs md:text-sm font-semibold text-slate-700 flex items-center gap-1.5">
                            <span class="bg-amber-100 text-amber-800 font-extrabold px-2 py-0.5 rounded-md text-[10px]">{{ formatRewardLogAmount(log) }}</span>
                            <span>{{ log.name }}</span>
                            <button v-if="isAdmin" @click="editRewardLog(log)" class="text-emerald-700 bg-emerald-50 border border-emerald-100 px-2 py-1 rounded-lg text-[10px] font-bold" title="보상 기록 수정">✏️ 수정</button>
                            <button v-if="isAdmin" @click="deleteRewardLog(log)" class="text-slate-400 hover:text-rose-600 bg-rose-50 hover:bg-rose-100 border border-rose-100 px-2 py-1 rounded-lg ml-auto text-[10px] font-bold transition-all flex items-center gap-1" title="최근 기록 삭제">
                                <i class="fa-solid fa-trash-can"></i> 삭제
                            </button>
                        </div>
                    </div>
                    </div>
                    <button v-if="group.logs.length < group.total" class="journal-more" @click="journalMonthLimits[group.key] += 20">이 달의 기록 더보기 · {{ group.total - group.logs.length }}건 남음</button>
                    </div>
                </section>
                <div v-if="olderJournalCount" class="journal-archive-footer">
                    <button class="journal-more" @click="showJournalArchive = !showJournalArchive" :aria-expanded="showJournalArchive">{{ showJournalArchive ? '이전 기록 접기 ↑' : '이전 기록 더보기 ↓' }} <span>{{ olderJournalCount }}건</span></button>
                </div>
            </section>
            <footer class="forest-footer"><div class="footer-friends" aria-hidden="true"><span class="villager lolly"></span><span class="footer-tree">🌳</span><span class="villager raymond"></span></div>🌿 <strong>지유와 지안의 스스로 숲</strong><span>오늘의 작은 노력도, 모두 소중해.</span><span class="footer-postmark">MADE WITH LOVE · FOR OUR LITTLE ISLANDERS</span></footer>
        </main>
        </Transition>
        </div>
        <nav v-if="tabletMode && ((!isAuthenticated && !deskVisible) || (isAuthenticated && showGoalChooser))"
             class="desk-return-dock" aria-label="태블릿 화면 이동">
            <button type="button" class="desk-switch" @click="returnToDoor">🏡 우리 집 현관 ↑</button>
        </nav>
      </div>
    </div>
    <script type="text/x-template" id="goal-navigation-template">
        <nav class="goal-navigation" aria-label="숙제방과 미래투자 이동"
            @keydown.left.prevent="$emit('switch-goal', 'A')" @keydown.right.prevent="$emit('switch-goal', 'B')">
            <button type="button" class="goal-arrow" @click="$emit('switch-goal', 'A')" :disabled="goal === 'A'" aria-label="왼쪽 숙제방으로 이동">←</button>
            <div class="goal-destinations">
                <button type="button" @click="$emit('switch-goal', 'A')" :aria-pressed="goal === 'A'">🌿 <span>숙제방</span></button>
                <span class="goal-route" aria-hidden="true">···</span>
                <button type="button" @click="$emit('switch-goal', 'B')" :aria-pressed="goal === 'B'">🌱 <span>미래투자</span></button>
            </div>
            <button type="button" class="goal-arrow" @click="$emit('switch-goal', 'B')" :disabled="goal === 'B'" aria-label="오른쪽 미래투자로 이동">→</button>
            <span class="sr-only" role="status">{{ goal === 'A' ? '숙제방, 두 공간 중 첫 번째' : '미래투자, 두 공간 중 두 번째' }}</span>
        </nav>
    </script>
    <script>
        const { createApp } = Vue;

        createApp({
            components: {
                ...(typeof window === 'undefined' ? {} : { HomeDesk: window.HomeDesk }),
                GoalNavigation: { template: '#goal-navigation-template', props: { goal: String }, emits: ['switch-goal'] }
            },
            data() {
                return {
                    isAdmin: false,          // 기본 화면 모드: 아이들 모드
                    adminToken: '',
                    showHomeDesk: false,
                    tabletMode: typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('desk') === '1',
                    deskVisible: true,
                    parentRequestLink: typeof window !== 'undefined'
                        && new URLSearchParams(window.location.search).get('parent') === 'requests',
                    parentDoorLink: typeof window !== 'undefined'
                        && new URLSearchParams(window.location.search).get('parent') === 'door',
                    pushState: '',
                    pushEnabled: false,
                    pushBusy: false,
                    pushHelp: '',
                    pushKey: '',
                    pushRegistration: null,
                    sunsetMode: false,
                    celebrating: false,
                    villagerReacting: false,
                    villagerGreeting: '',
                    villagerGreetingIndex: 0,
                    villagerReactionId: 0,
                    villagerReactionTimer: null,
                    greetingIndex: 0,
                    guideGreetings: ['어서 와! 오늘은 어떤 멋진 도전을 해볼까?', '작은 일도 스스로 해냈다면, 그건 정말 큰 한 걸음이야!', '조금 어려워도 괜찮아. 잠깐 쉬었다가 다시 해보자!', '너의 속도로 천천히. 나는 늘 네 편이야!', '숙제 하나, 뿌듯함 하나! 오늘의 너를 응원해.'],
                    isAuthenticated: false,
                    showGoalChooser: false,
                    childNames: [],
                    loginPin: '',
                    currentGoalType: 'A',
                    goalSlideName: 'goal-next',
                    journalNow: Date.now(),
                    showJournalArchive: false,
                    journalMonthLimits: {},
                    selectedChild: '',       // 선택된 아이 이름
                    childrenData: {},        // 전체 아이들의 데이터 컨테이너
                    headerColors: [
                        "bg-rose-50 border-rose-100 text-rose-800",
                        "bg-emerald-50 border-emerald-100 text-emerald-800",
                        "bg-sky-50 border-sky-100 text-sky-800",
                        "bg-amber-50 border-amber-100 text-amber-800",
                        "bg-purple-50 border-purple-100 text-purple-800",
                        "bg-cyan-50 border-cyan-100 text-cyan-800"
                    ],
                    btnColors: [
                        "text-rose-600 bg-rose-100 hover:bg-rose-200",
                        "text-emerald-600 bg-emerald-100 hover:bg-emerald-200",
                        "text-sky-600 bg-sky-100 hover:bg-sky-200",
                        "text-amber-600 bg-amber-100 hover:bg-amber-200",
                        "text-purple-600 bg-purple-100 hover:bg-purple-200",
                        "text-cyan-600 bg-cyan-100 hover:bg-cyan-200"
                    ]
                }
            },
            computed: {
                pendingParentCount() {
                    return this.allPendingTasks.length + this.allPendingRewards.length
                        + this.allFutureRewardRequests.filter(item => item.status === 'pending').length;
                },
                activeVillager() { return this.villagerFor(this.selectedChild); },
                islandDate() {
                    return new Intl.DateTimeFormat('ko-KR', { month: 'long', day: 'numeric', weekday: 'long' }).format(new Date());
                },
                forestTasks() { return Object.values(this.activeSubjects).flat(); },
                finishedTasks() { return this.forestTasks.filter(task => task.completed).length; },
                approvedTasks() { return this.forestTasks.filter(task => task.completed && task.approved).length; },
                taskProgress() { return this.forestTasks.length ? Math.round(this.finishedTasks / this.forestTasks.length * 100) : 0; },
                forestMessage() {
                    if (!this.forestTasks.length) return '어떤 도전의 씨앗을 심어볼까?';
                    if (this.approvedTasks === this.forestTasks.length) return '모든 도전 승인 완료! 오늘의 숲이 무럭무럭!';
                    if (this.taskProgress === 100) return '모두 해냈어! 엄빠의 확인을 기다려요.';
                    if (this.finishedTasks) return '잘하고 있어! 작은 새싹이 자라는 중이야.';
                    return '첫 번째 도전, 너라면 할 수 있어!';
                },
                // 아이 목록 취합
                childList() {
                    return Object.keys(this.childrenData);
                },
                // 선택된 아이의 전체 정보 반환
                activeChildData() {
                    return this.childrenData[this.selectedChild] || { reward_minutes: 0, points: 0, point_goal: 159000, subjects_a: {}, subjects_b: {}, pending_rewards: [], used_rewards_today: [] };
                },
                activeSubjects() {
                    return this.currentGoalType === 'B' ? (this.activeChildData.subjects_b || {}) : (this.activeChildData.subjects_a || {});
                },
                boardSubjects() {
                    // Keep the original index for API actions when approved rows are hidden.
                    return Object.fromEntries(Object.entries(this.activeSubjects).map(([name, tasks]) => [name,
                        tasks.map((task, sourceIndex) => ({ ...task, sourceIndex })).filter(task => !task.approved)
                    ]));
                },
                journalBuckets() {
                    const today = new Date(this.journalNow + 9 * 3600000);
                    const start = Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate() - 6) - 9 * 3600000;
                    const recent = [], months = {};
                    const logs = (this.activeChildData.used_rewards_today || []).map((log, index) => ({ ...log,
                        journalKey: `${log.timestamp || 'legacy'}-${index}`, journalDate: this.eventDate(log.approved_at || log.timestamp, log.time)
                    })).sort((a, b) => (b.journalDate?.getTime() || 0) - (a.journalDate?.getTime() || 0));
                    for (const log of logs) {
                        if (log.journalDate && log.journalDate.getTime() >= start) { recent.push(log); continue; }
                        const date = log.journalDate && new Date(log.journalDate.getTime() + 9 * 3600000);
                        const key = date ? `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, '0')}` : 'unknown';
                        (months[key] ||= []).push(log);
                    }
                    return { recent, months };
                },
                olderJournalCount() { return Object.values(this.journalBuckets.months).reduce((sum, logs) => sum + logs.length, 0); },
                journalGroups() {
                    const groups = [{ key: 'recent', logs: this.journalBuckets.recent, total: this.journalBuckets.recent.length }];
                    if (this.showJournalArchive) {
                        const keys = Object.keys(this.journalBuckets.months).sort((a, b) => a === 'unknown' ? 1 : b === 'unknown' ? -1 : b.localeCompare(a));
                        for (const key of keys) {
                            const logs = this.journalBuckets.months[key];
                            groups.push({ key, label: key === 'unknown' ? '날짜를 알 수 없는 기록' : `${key.slice(0, 4)}년 ${Number(key.slice(5))}월`,
                                total: logs.length, logs: logs.slice(0, this.journalMonthLimits[key] || 0) });
                        }
                    }
                    return groups;
                },
                pointGoal() {
                    const goal = Number(this.activeChildData.point_goal);
                    return Number.isFinite(goal) && goal > 0 ? goal : 159000;
                },
                currentPoints() {
                    const points = Number(this.activeChildData.points);
                    return Number.isFinite(points) ? Math.max(0, points) : 0;
                },
                remainingPoints() { return Math.max(0, this.pointGoal - this.currentPoints); },
                pointProgress() { return Math.min(100, Math.round(this.currentPoints / this.pointGoal * 100)); },
                // 해당 아이의 승인 대기 중인 사용 요청들의 분 합계
                totalPendingMinutes() {
                    return (this.activeChildData.pending_rewards || []).reduce((sum, item) => sum + item.minutes, 0);
                },
                // 모든 아이들의 완료 승인 대기 상태인 숙제를 통합 취합 (엄빠 대시보드용)
                allPendingTasks() {
                    const list = [];
                    for (const [childName, data] of Object.entries(this.childrenData)) {
                        for (const goalType of ['A', 'B']) {
                            const subjects = goalType === 'B' ? data.subjects_b || {} : data.subjects_a || {};
                            for (const [subjName, tasks] of Object.entries(subjects)) {
                                tasks.forEach((task, idx) => {
                                    if (task.completed && !task.approved) {
                                        list.push({ child: childName, subject: subjName, index: idx, title: task.title, reward_minutes: task.reward_minutes || 5, goal_type: goalType, requested_at: task.requested_at });
                                    }
                                });
                            }
                        }
                    }
                    return list;
                },
                allPendingHomeworkTasks() {
                    return this.allPendingTasks.filter(task => task.goal_type === 'A');
                },
                allPendingInvestmentTasks() {
                    return this.allPendingTasks.filter(task => task.goal_type === 'B');
                },
                // 모든 아이들의 사용 허락 대기 상태인 보상 통합 취합 (엄빠 대시보드용)
                allPendingRewards() {
                    const list = [];
                    for (const [childName, data] of Object.entries(this.childrenData)) {
                        (data.pending_rewards || []).forEach(item => {
                            list.push({
                                child: childName,
                                id: item.id,
                                requested_at: item.requested_at,
                                minutes: item.minutes,
                                name: item.name
                            });
                        });
                    }
                    return list;
                },
                allFutureRewardRequests() {
                    const list = [];
                    for (const [childName, data] of Object.entries(this.childrenData)) {
                        (data.future_reward_requests || []).forEach((request, index) => {
                            list.push({
                                child: childName,
                                index,
                                type: request.type,
                                points: request.points || 0,
                                amount: request.amount || 0,
                                time: request.time || '시간 미상',
                                requested_at: request.requested_at,
                                approved_at: request.approved_at,
                                approved_time: request.approved_time,
                                status: request.status || 'pending'
                            });
                        });
                    }
                    return list;
                }
            },
            watch: {
                selectedChild() { this.resetVillagerGreeting(); this.resetJournal(); },
                currentGoalType() { this.resetVillagerGreeting(); this.resetJournal(); },
                isAuthenticated(value) { if (!value) this.resetVillagerGreeting(); }
            },
            beforeUnmount() {
                this.resetVillagerGreeting();
                document.removeEventListener('visibilitychange', this.refreshParentRequests);
            },
            mounted() {
                document.addEventListener('visibilitychange', this.refreshParentRequests);
                try { this.sunsetMode = localStorage.getItem('forest-sunset') === 'true'; } catch (error) {}
                this.fetchChildren();
                // 5초마다 주기적으로 다른 브라우저의 업데이트 상황 실시간 패치
                setInterval(() => {
                    if (this.isAuthenticated && !this.showGoalChooser) this.fetchData(false);
                }, 5000);
            },
            methods: {
                async openIslandLogin() {
                    this.deskVisible = false;
                    await this.$nextTick();
                    window.scrollTo(0, 0);
                },
                async returnToDoor() {
                    this.goHome();
                    this.deskVisible = true;
                    await this.$nextTick();
                    window.scrollTo(0, 0);
                },
                async openHomeDesk() {
                    this.showHomeDesk = true;
                    await this.$nextTick();
                    document.getElementById('home-desk')?.scrollIntoView({ block: 'start' });
                },
                refreshParentRequests() {
                    if (!document.hidden && this.isAdmin) this.fetchData();
                },
                openParentRequests() {
                    const section = document.getElementById('parent-requests');
                    section?.focus({ preventScroll: true });
                    section?.scrollIntoView({ block: 'start' });
                },
                async prepareParentPush() {
                    this.pushState = '';
                    this.pushEnabled = false;
                    this.pushHelp = '';
                    const appleMobile = /iPhone|iPad|iPod/.test(navigator.userAgent)
                        || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
                    if (appleMobile && !navigator.standalone && !matchMedia('(display-mode: standalone)').matches) {
                        this.pushHelp = '아이폰에서는 Safari의 공유 메뉴에서 홈 화면에 추가한 뒤, 홈 화면 아이콘으로 다시 열어 주세요.';
                        return;
                    }
                    if (!window.isSecureContext || !('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
                        this.pushHelp = '이 브라우저에서는 휴대폰 알림을 켤 수 없어요. HTTPS 주소를 지원 브라우저로 열어 주세요.';
                        return;
                    }
                    try {
                        const response = await fetch('/api/parent-push/config', {
                            headers: { Authorization: 'Bearer ' + this.adminToken }
                        });
                        if (!response.ok) throw new Error('config');
                        const config = await response.json();
                        if (!config.public_key) {
                            this.pushHelp = '서버에서 휴대폰 알림을 준비 중이에요.';
                            return;
                        }
                        await navigator.serviceWorker.register('/parent-worker.js');
                        this.pushRegistration = await navigator.serviceWorker.ready;
                        this.pushKey = config.public_key;
                        this.pushEnabled = !!await this.pushRegistration.pushManager.getSubscription();
                        this.pushState = 'ready';
                        this.pushHelp = this.pushEnabled ? '이 기기로 새 요청 알림을 받아요.' : '이 기기에서만 알림을 켜요.';
                    } catch {
                        this.pushHelp = '알림 설정을 불러오지 못했어요. 다시 로그인해 주세요.';
                    }
                },
                async toggleParentPush() {
                    if (this.pushBusy || !this.pushRegistration) return;
                    this.pushBusy = true;
                    let created = null;
                    try {
                        const manager = this.pushRegistration.pushManager;
                        if (this.pushEnabled) {
                            const subscription = await manager.getSubscription();
                            if (subscription) {
                                await this.updatePushDevice('remove', { endpoint: subscription.endpoint });
                                await subscription.unsubscribe();
                            }
                            this.pushEnabled = false;
                            this.pushHelp = '이 기기의 알림을 껐어요.';
                        } else {
                            if (await Notification.requestPermission() !== 'granted') {
                                this.pushHelp = '브라우저 또는 휴대폰 설정에서 알림을 허용해 주세요.';
                                return;
                            }
                            const key = this.pushKey.replace(/-/g, '+').replace(/_/g, '/');
                            const bytes = Uint8Array.from(atob(key), char => char.charCodeAt(0));
                            let subscription = await manager.getSubscription();
                            if (!subscription) {
                                subscription = await manager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes });
                                created = subscription;
                            }
                            await this.updatePushDevice('register', { subscription: subscription.toJSON() });
                            this.pushEnabled = true;
                            this.pushHelp = '이 기기로 새 요청 알림을 받아요.';
                        }
                    } catch {
                        if (created) await created.unsubscribe().catch(() => {});
                        this.pushHelp = '알림 설정을 저장하지 못했어요. 다시 시도해 주세요.';
                    } finally {
                        this.pushBusy = false;
                    }
                },
                async updatePushDevice(action, payload) {
                    const response = await fetch('/api/parent-push/' + action, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ ...payload, admin_token: this.adminToken })
                    });
                    if (!response.ok) throw new Error('subscription');
                },
                eventDate(timestamp, legacyTime) {
                    const seconds = Number(timestamp);
                    if (Number.isFinite(seconds) && seconds > 0) {
                        const date = new Date(seconds * 1000);
                        if (!Number.isNaN(date.getTime())) return date;
                    }
                    // Legacy display times have no timezone. Keep their recorded wall time in Korea.
                    if (typeof legacyTime === 'string' && /^[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}/.test(legacyTime)) {
                        const normalized = legacyTime.replace(' ', 'T');
                        const date = new Date(/[zZ]|[+-][0-9]{2}:?[0-9]{2}$/.test(normalized) ? normalized : normalized + '+09:00');
                        if (!Number.isNaN(date.getTime())) return date;
                    }
                    return null;
                },
                formatEventTime(timestamp, legacyTime) {
                    const date = this.eventDate(timestamp, legacyTime);
                    if (!date) return '기록 없음';
                    return new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(date);
                },
                isApprovalLog(log) {
                    return !!log.approved_at || Object.hasOwn(log, 'requested_at') || (log.name || '').startsWith('숙제 승인:') || log.direction === -1;
                },
                resetJournal() { this.showJournalArchive = false; this.journalMonthLimits = {}; this.journalNow = Date.now(); },
                toggleJournalMonth(key) { this.journalMonthLimits[key] = this.journalMonthLimits[key] ? 0 : 20; },
                villagerFor(childName) {
                    if ((childName || '').includes('지안')) return { key: 'raymond', name: '잭슨', greetings: ['지안아, 오늘도 멋지게 해보자!', '차근차근, 너라면 할 수 있어!', '훌륭해! 오늘도 한 뼘 성장했네.'] };
                    return { key: 'lolly', name: '사이다', greetings: ['지유야, 만나서 반가워! 퐁퐁♪', '작은 도전도 정말 멋져!', '너의 꿈을 함께 응원할게!'] };
                },
                resetVillagerGreeting() {
                    clearTimeout(this.villagerReactionTimer);
                    this.villagerReacting = false;
                    this.villagerGreetingIndex = 0;
                },
                greetVillager() {
                    clearTimeout(this.villagerReactionTimer);
                    const greetings = this.activeVillager.greetings;
                    this.villagerGreeting = greetings[this.villagerGreetingIndex++ % greetings.length];
                    this.villagerReactionId++;
                    this.villagerReacting = true;
                    this.villagerReactionTimer = setTimeout(() => { this.villagerReacting = false; }, 2600);
                },
                toggleSunset() {
                    this.sunsetMode = !this.sunsetMode;
                    try { localStorage.setItem('forest-sunset', String(this.sunsetMode)); } catch (error) {}
                },
                nextGreeting() { this.greetingIndex = (this.greetingIndex + 1) % this.guideGreetings.length; },
                celebrate() {
                    this.celebrating = true;
                    setTimeout(() => { this.celebrating = false; }, 2500);
                },
                subjectSticker(name) {
                    if (/수학|계산/.test(name)) return '🧮';
                    if (/국어|독서|읽기/.test(name)) return '📚';
                    if (/영어|언어/.test(name)) return '✉️';
                    if (/예체능|음악|미술/.test(name)) return '🎨';
                    if (/운동|체육/.test(name)) return '⚽';
                    return this.currentGoalType === 'B' ? '🌱' : '✏️';
                },
                formatRewardLogAmount(log) {
                    const isPoints = log.unit === 'points' || (!log.unit && log.goal_type === 'B');
                    const unit = isPoints ? '포인트' : '분';
                    const amount = Number(log.minutes) || 0;
                    const signedAmount = log.direction === -1 ? -Math.abs(amount) : amount;
                    return `${signedAmount > 0 ? '+' : ''}${signedAmount} ${unit}`;
                },
                async fetchChildren() {
                    try {
                        const response = await fetch('/api/children');
                        const data = await response.json();
                        this.childNames = data.children || [];
                    } catch (error) {
                        console.error('자녀 목록 조회 에러:', error);
                    }
                },
                async loginChild() {
                    if (!this.selectedChild || !this.loginPin) {
                        Swal.fire('입력 필요', '아이와 비밀번호를 선택해 주세요.', 'warning');
                        return;
                    }
                    const response = await fetch('/api/child/login', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ child: this.selectedChild, pin: this.loginPin })
                    });
                    const result = await response.json();
                    if (!result.success) {
                        Swal.fire('인증 실패', result.message, 'error');
                        return;
                    }
                    this.currentGoalType = result.goal_type || 'A';
                    this.isAuthenticated = true;
                    this.showGoalChooser = true;
                    this.loginPin = '';
                },
                enterGoal(goalType) {
                    this.currentGoalType = goalType;
                    this.showGoalChooser = false;
                    this.fetchData(true);
                },
                switchGoal(goalType) {
                    if (goalType === this.currentGoalType) return;
                    this.goalSlideName = goalType === 'B' ? 'goal-next' : 'goal-previous';
                    this.currentGoalType = goalType;
                    if (!this.isAdmin) window.scrollTo({ top: 0, behavior: 'instant' });
                    this.fetchData(false);
                },
                goHome() {
                    this.adminToken = '';
                    this.loginPin = '';
                    this.showHomeDesk = false;
                    this.isAuthenticated = false;
                    this.showGoalChooser = false;
                    this.isAdmin = false;
                    this.selectedChild = '';
                    this.childrenData = {};
                    this.fetchChildren();
                },
                async requestFutureReward(requestType) {
                    const points = this.activeChildData.points || 0;
                    if (points <= 0) {
                        Swal.fire('포인트가 부족해요', '포인트를 모은 뒤 요청해 주세요.', 'warning');
                        return;
                    }
                    const { value: amount } = await Swal.fire({
                        title: requestType === '현금' ? '얼마를 받을까요?' : '얼마를 투자할까요?',
                        input: 'number',
                        inputAttributes: { min: 1, step: 1 },
                        inputPlaceholder: '금액(원)을 입력해 주세요',
                        showCancelButton: true,
                        confirmButtonText: '요청하기',
                        cancelButtonText: '취소',
                        inputValidator: value => (!value || parseInt(value, 10) <= 0 ? '1원 이상 입력해 주세요.' : undefined)
                    });
                    if (!amount) return;
                    const result = await Swal.fire({
                        title: `${requestType}으로 바꿔 주세요`,
                        text: `현재 모은 ${points}P를 ${parseInt(amount, 10).toLocaleString()}원 ${requestType}으로 요청할까요?`,
                        icon: 'question',
                        showCancelButton: true,
                        confirmButtonText: '요청하기',
                        cancelButtonText: '취소'
                    });
                    if (!result.isConfirmed) return;
                    const response = await fetch('/api/future-reward/request', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ child: this.selectedChild, request_type: requestType, amount: parseInt(amount, 10) })
                    });
                    const data = await response.json();
                    if (data.success) {
                        await this.fetchData();
                        Swal.fire('요청 완료', '부모님께 요청 내용을 남겼어요.', 'success');
                    } else Swal.fire('요청 실패', data.message, 'error');
                },
                async approveFutureReward(childName, requestIndex) {
                    const result = await Swal.fire({
                        title: '현금·주식 요청을 승인할까요?',
                        text: '승인 및 지급 완료로 기록됩니다.',
                        icon: 'question',
                        showCancelButton: true,
                        confirmButtonText: '승인 및 지급',
                        cancelButtonText: '취소'
                    });
                    if (!result.isConfirmed) return;
                    const response = await fetch('/api/future-reward/approve', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ child: childName, index: requestIndex })
                    });
                    const data = await response.json();
                    if (data.success) {
                        await this.fetchData();
                        Swal.fire('지급 완료', '미래투자 요청을 승인하고 지급 완료로 기록했습니다.', 'success');
                    } else Swal.fire('처리 실패', data.message, 'error');
                },
                async rejectFutureReward(childName, requestIndex) {
                    const result = await Swal.fire({
                        title: '요청을 거절할까요?',
                        icon: 'warning',
                        showCancelButton: true,
                        confirmButtonText: '거절',
                        cancelButtonText: '취소'
                    });
                    if (!result.isConfirmed) return;
                    const response = await fetch('/api/future-reward/reject', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ child: childName, index: requestIndex })
                    });
                    const data = await response.json();
                    if (data.success) await this.fetchData();
                    else Swal.fire('처리 실패', data.message, 'error');
                },
                async addSubjectFor(goalType) {
                    const previousGoalType = this.currentGoalType;
                    this.currentGoalType = goalType;
                    await this.addSubject();
                    this.currentGoalType = previousGoalType;
                    await this.fetchData();
                },
                async requestGameReward() {
                    const { value: minutes } = await Swal.fire({
                        title: '게임을 몇 분 할까요?',
                        input: 'number',
                        inputAttributes: { min: 1, step: 1 },
                        inputPlaceholder: '사용할 시간(분)',
                        showCancelButton: true,
                        confirmButtonText: '게임 요청',
                        cancelButtonText: '취소',
                        inputValidator: value => (!value || parseInt(value, 10) <= 0 ? '1분 이상 입력해 주세요.' : undefined)
                    });
                    if (minutes) this.requestUseReward(parseInt(minutes, 10), '게임 🎮');
                },
                // 데이터 비동기 조회
                async fetchData(firstLoad = false) {
                    try {
                        const scope = this.isAdmin ? '' : `&child=${encodeURIComponent(this.selectedChild)}`;
                        const response = await fetch(`/api/data?t=${Date.now()}${scope}`, { cache: 'no-store' });
                        const data = await response.json();
                        this.childrenData = data.children || {};
                        this.journalNow = Date.now();
                        
                        // 첫 로딩 시, 기본 첫 번째 아이를 선택 처리
                        if (!this.childrenData[this.selectedChild] && this.childList.length > 0) this.selectedChild = this.childList[0];
                    } catch (error) {
                        console.error("실시간 동기화 에러:", error);
                    }
                },
                // 아이 탭 클릭
                selectChild(childName) {
                    this.selectedChild = childName;
                    if (this.isAdmin && this.childrenData[childName]) {
                        this.currentGoalType = this.childrenData[childName].goal_type || 'A';
                    }
                },
                // 엄빠 로그인 인증 및 전환
                async switchToAdmin() {
                    const { value: pin } = await Swal.fire({
                        title: '🔒 엄빠 모드 로그인',
                        text: 'PIN 비밀번호 4자리를 입력하세요.',
                        input: 'password',
                        inputPlaceholder: '비밀번호 4자리',
                        inputAttributes: {
                            maxlength: '4',
                            autocapitalize: 'off',
                            autocorrect: 'off'
                        },
                        showCancelButton: true,
                        confirmButtonText: '확인',
                        cancelButtonText: '취소',
                        confirmButtonColor: '#8B5CF6'
                    });

                    if (pin) {
                        const response = await fetch('/api/verify-pin', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ pin: pin })
                        });
                        const result = await response.json();
                        
                        if (result.success) {
                            this.isAdmin = true;
                            this.adminToken = result.admin_token;
                            this.isAuthenticated = true;
                            this.showGoalChooser = false;
                            this.currentGoalType = 'A';
                            this.prepareParentPush();
                            if (this.parentRequestLink || this.parentDoorLink) {
                                await this.fetchData();
                                await this.$nextTick();
                                if (this.parentDoorLink) this.openHomeDesk();
                                else this.openParentRequests();
                                return;
                            }
                            Swal.fire({
                                title: '엄빠 모드로 변경 완료!',
                                text: '다자녀 숙제 및 쿠폰 일괄 통합 관리판이 활성화되었습니다.',
                                icon: 'success',
                                timer: 1500,
                                showConfirmButton: false
                            });
                            this.fetchData();
                        } else {
                            Swal.fire('인증 실패 😭', result.message, 'error');
                        }
                    }
                },
                // 아이들 화면으로 전환
                switchToKids() {
                    this.goHome();
                    Swal.fire({
                        title: '아이들 모드 전환',
                        text: '열심히 공부하고 칭찬 자유 시간을 차곡차곡 받아보세요!',
                        icon: 'info',
                        timer: 1500,
                        showConfirmButton: false
                    });
                },
                // 동적 아이 추가 (엄빠 모드 전용)
                async addChild() {
                    const { value: name } = await Swal.fire({
                        title: '🧒 아이 등록하기',
                        text: '아이의 이름 또는 닉네임을 적어주세요.',
                        input: 'text',
                        inputPlaceholder: '예: 첫째 민우 🧑, 둘째 수지 👧',
                        showCancelButton: true,
                        confirmButtonText: '추가',
                        cancelButtonText: '취소',
                        confirmButtonColor: '#10B981',
                        inputValidator: (value) => {
                            if (!value || !value.trim()) {
                                return '공백은 등록할 수 없습니다!';
                            }
                        }
                    });

                    if (name) {
                        const response = await fetch('/api/child/add', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ name: name.trim() })
                        });
                        const result = await response.json();
                        if (result.success) {
                            this.selectedChild = name.trim();
                            this.fetchData();
                        } else {
                            Swal.fire('경고', result.message, 'warning');
                        }
                    }
                },
                // 동적 아이 삭제 (엄빠 모드 전용)
                async deleteChild() {
                    const target = this.selectedChild;
                    const result = await Swal.fire({
                        title: '정말 삭제하시겠습니까?',
                        text: `[${target}] 아이의 방을 완전히 폐쇄하며 관련된 모든 숙제 및 보상 누적 시간이 영구 파괴됩니다!`,
                        icon: 'warning',
                        showCancelButton: true,
                        confirmButtonText: '네, 삭제할래요',
                        cancelButtonText: '취소',
                        confirmButtonColor: '#EF4444'
                    });

                    if (result.isConfirmed) {
                        const response = await fetch('/api/child/delete', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ name: target })
                        });
                        const res = await response.json();
                        if (res.success) {
                            const survived = this.childList.filter(c => c !== target);
                            this.selectedChild = survived.length > 0 ? survived[0] : '';
                            this.fetchData();
                        }
                    }
                },
                // 엄빠 비밀번호 확인 헬퍼
                async verifyPin() {
                    if (this.isAdmin) return true;
                    const { value: pin } = await Swal.fire({
                        title: '🔒 엄빠 확인',
                        text: '수동 조정을 하려면 PIN 비밀번호 4자리를 입력하세요.',
                        input: 'password',
                        inputPlaceholder: '비밀번호 입력',
                        inputAttributes: { maxlength: '4', autocapitalize: 'off', autocorrect: 'off' },
                        showCancelButton: true,
                        confirmButtonText: '확인',
                        cancelButtonText: '취소',
                        confirmButtonColor: '#8B5CF6'
                    });
                    if (!pin) return false;

                    const response = await fetch('/api/verify-pin', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ pin: pin })
                    });
                    const result = await response.json();
                    if (result.success) {
                        return true;
                    } else {
                        Swal.fire('인증 실패 😭', result.message, 'error');
                        return false;
                    }
                },
                // 수동 시간 차감 (-) (시간을 잘못 입력했을 때 쉽게 마이너스)
                async deductReward() {
                    if (!(await this.verifyPin())) return;

                    const { value: formValues } = await Swal.fire({
                        title: `➖ [${this.selectedChild}] ${this.currentGoalType === 'B' ? '포인트' : '시간'} 수동 차감 (-)`,
                        html: `<p class="text-xs text-rose-600 mb-2 font-bold">${this.currentGoalType === 'B' ? '차감할 포인트' : '차감할 분'}을 입력해 주세요.</p>` +
                            `<input id="swal-input-deduct-minutes" type="number" min="1" class="swal2-input" placeholder="차감할 ${this.currentGoalType === 'B' ? '포인트' : '분'} 입력">` +
                            '<input id="swal-input-deduct-reason" type="text" class="swal2-input" placeholder="차감 사유 (예: 시간 실수로 재입력)">',
                        showCancelButton: true,
                        confirmButtonText: '시간 차감하기',
                        cancelButtonText: '취소',
                        confirmButtonColor: '#EF4444',
                        preConfirm: () => {
                            const val = document.getElementById('swal-input-deduct-minutes').value;
                            const minutes = parseInt(val, 10);
                            if (!Number.isInteger(minutes) || minutes <= 0) {
                                Swal.showValidationMessage('1분 이상의 올바른 숫자를 입력해 주세요.');
                                return false;
                            }
                            const reason = document.getElementById('swal-input-deduct-reason').value.trim();
                            return {
                                minutes: -minutes, // 음수로 변환하여 전달
                                reason: reason || `${this.currentGoalType === 'B' ? '포인트' : '시간'} 실수 재입력 수동 차감`
                            };
                        }
                    });

                    if (!formValues) return;
                    const response = await fetch('/api/reward/adjust', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            child: this.selectedChild,
                            minutes: formValues.minutes,
                            reason: formValues.reason,
                            goal_type: this.currentGoalType
                        })
                    });
                    const result = await response.json();
                    if (result.success) {
                        await this.fetchData();
                        Swal.fire('차감 완료 👍', `[${this.selectedChild}] ${this.currentGoalType === 'B' ? '포인트' : '보상 시간'} ${Math.abs(formValues.minutes)}${this.currentGoalType === 'B' ? 'P' : '분'} 차감되었습니다.`, 'success');
                    } else {
                        Swal.fire('차감 실패 😭', result.message, 'error');
                    }
                },
                // 수동 시간 추가 (+)
                async addReward() {
                    if (!(await this.verifyPin())) return;

                    const { value: formValues } = await Swal.fire({
                        title: `➕ [${this.selectedChild}] ${this.currentGoalType === 'B' ? '포인트' : '시간'} 수동 추가 (+)`,
                        html: `<p class="text-xs text-emerald-600 mb-2 font-bold">추가할 ${this.currentGoalType === 'B' ? '포인트' : '보상 시간'}을 입력해 주세요.</p>` +
                            `<input id="swal-input-add-minutes" type="number" min="1" class="swal2-input" placeholder="추가할 ${this.currentGoalType === 'B' ? '포인트' : '분'} 입력">` +
                            '<input id="swal-input-add-reason" type="text" class="swal2-input" placeholder="추가 사유 (예: 착한 일 보상)">',
                        showCancelButton: true,
                        confirmButtonText: '시간 추가하기',
                        cancelButtonText: '취소',
                        confirmButtonColor: '#10B981',
                        preConfirm: () => {
                            const val = document.getElementById('swal-input-add-minutes').value;
                            const minutes = parseInt(val, 10);
                            if (!Number.isInteger(minutes) || minutes <= 0) {
                                Swal.showValidationMessage('1분 이상의 올바른 숫자를 입력해 주세요.');
                                return false;
                            }
                            const reason = document.getElementById('swal-input-add-reason').value.trim();
                            return {
                                minutes: minutes,
                                reason: reason || `${this.currentGoalType === 'B' ? '포인트' : '시간'} 수동 추가`
                            };
                        }
                    });

                    if (!formValues) return;
                    const response = await fetch('/api/reward/adjust', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            child: this.selectedChild,
                            minutes: formValues.minutes,
                            reason: formValues.reason,
                            goal_type: this.currentGoalType
                        })
                    });
                    const result = await response.json();
                    if (result.success) {
                        await this.fetchData();
                        Swal.fire('추가 완료 👍', `[${this.selectedChild}] ${this.currentGoalType === 'B' ? '포인트' : '보상 시간'} +${formValues.minutes}${this.currentGoalType === 'B' ? 'P' : '분'} 추가되었습니다.`, 'success');
                    } else {
                        Swal.fire('추가 실패 😭', result.message, 'error');
                    }
                },
                // 엄빠 전용 보상 시간 수동 조정
                async adjustReward() {
                    const { value: formValues } = await Swal.fire({
                        title: `[${this.selectedChild}] ${this.currentGoalType === 'B' ? '보상 포인트' : '보상 시간'} 조정`,
                        html: `<input id="swal-input-adjust-minutes" type="number" class="swal2-input" placeholder="예: -5 또는 10 ${this.currentGoalType === 'B' ? '포인트' : '분'}">` +
                            '<input id="swal-input-adjust-reason" type="text" class="swal2-input" placeholder="사유 (선택사항)">',
                        footer: '음수는 차감됩니다. 예: -5',
                        showCancelButton: true,
                        confirmButtonText: '적용',
                        cancelButtonText: '취소',
                        confirmButtonColor: '#F59E0B',
                        preConfirm: () => {
                            const minutes = parseInt(document.getElementById('swal-input-adjust-minutes').value, 10);
                            if (!Number.isInteger(minutes) || minutes === 0) {
                                Swal.showValidationMessage('0이 아닌 정수로 입력해 주세요. 예: -5');
                                return false;
                            }
                            return {
                                minutes,
                                reason: document.getElementById('swal-input-adjust-reason').value.trim()
                            };
                        }
                    });

                    if (!formValues) return;
                    const response = await fetch('/api/reward/adjust', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            child: this.selectedChild,
                            minutes: formValues.minutes,
                            reason: formValues.reason || '엄빠 수동 조정',
                            goal_type: this.currentGoalType
                        })
                    });
                    const result = await response.json();
                    if (result.success) {
                        await this.fetchData();
                        Swal.fire('적용 완료', `[${this.selectedChild}] ${this.currentGoalType === 'B' ? '포인트' : '보상 시간'} ${result.minutes > 0 ? '+' : ''}${result.minutes}${this.currentGoalType === 'B' ? 'P' : '분'} 조정되었습니다.`, 'success');
                    } else {
                        Swal.fire('조정 실패', result.message, 'error');
                    }
                },
                async editRewardLog(log) {
                    if (!this.isAdmin) return;
                    if (!this.adminToken) {
                        await Swal.fire('엄빠 로그인 필요', '처음 화면으로 돌아가 엄빠 모드로 다시 로그인해 주세요.', 'info');
                        return;
                    }
                    const child = this.selectedChild;
                    const original = { ...log };
                    const isPoints = log.unit === 'points' || (!log.unit && log.goal_type === 'B');
                    const unit = isPoints ? '포인트' : '분';
                    const knownDirection = [1, -1].includes(log.direction) ? log.direction :
                        (log.unit === 'points' || log.goal_type === 'B' || (log.name || '').startsWith('숙제 승인:') ? 1 : null);
                    const { value } = await Swal.fire({
                        title: '✏️ 보상 여행 일지 수정',
                        html: '<label for="edit-log-name">기록 내용</label><input id="edit-log-name" class="swal2-input" maxlength="200">' +
                            '<label for="edit-log-amount">수량 (' + unit + ')</label><input id="edit-log-amount" class="swal2-input" type="number" step="1">' +
                            (knownDirection === null ? '<label for="edit-log-direction">이전 기록의 종류를 골라 주세요</label><select id="edit-log-direction" class="swal2-select"><option value="">선택해 주세요</option><option value="1">보상 적립 / 수동 조정 (음수는 차감)</option><option value="-1">쿠폰 사용 (양수는 사용량)</option></select>' : '') +
                            '<p class="text-xs mt-3">수량을 바꾸면 현재 잔액에도 차이가 반영돼요. 단위와 날짜는 유지됩니다.</p>',
                        showCancelButton: true, confirmButtonText: '수정 저장', cancelButtonText: '취소',
                        didOpen: () => {
                            document.getElementById('edit-log-name').value = original.name;
                            document.getElementById('edit-log-amount').value = original.minutes;
                        },
                        preConfirm: () => {
                            const name = document.getElementById('edit-log-name').value.trim();
                            const raw = document.getElementById('edit-log-amount').value;
                            const minutes = Number(raw);
                            const direction = knownDirection ?? Number(document.getElementById('edit-log-direction').value);
                            if (!name || !raw || !Number.isSafeInteger(minutes) || ![1, -1].includes(direction) || (direction === -1 && minutes < 0)) {
                                Swal.showValidationMessage('내용, 올바른 정수 수량, 기록 종류를 확인해 주세요.');
                                return false;
                            }
                            return { name, minutes, direction };
                        }
                    });
                    if (!value) return;
                    try {
                        const response = await fetch('/api/reward/log/edit', {
                            method: 'POST', headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ ...value, child, timestamp: original.timestamp,
                                original_minutes: original.minutes, original_name: original.name,
                                admin_token: this.adminToken })
                        });
                        const result = await response.json();
                        if (!response.ok || !result.success) {
                            await Swal.fire('수정하지 못했어요', result.message || result.detail || '입력 내용을 확인해 주세요.', 'error');
                            return;
                        }
                        await this.fetchData();
                        Swal.fire('수정 완료 🌿', '기록과 보상 잔액에 반영했어요.', 'success');
                    } catch (error) {
                        Swal.fire('연결 확인', '저장 결과를 확인하지 못했어요. 새로고침하여 기록을 확인해 주세요.', 'error');
                    }
                },
                // 엄빠 전용 최근 보상 기록 삭제
                async deleteRewardLog(log) {
                    if (!this.isAdmin || !this.adminToken) return;
                    const result = await Swal.fire({
                        title: '최근 기록을 삭제할까요?',
                        text: `${this.formatRewardLogAmount(log)} ${log.name}`,
                        icon: 'warning',
                        showCancelButton: true,
                        confirmButtonText: '삭제',
                        cancelButtonText: '취소',
                        confirmButtonColor: '#EF4444'
                    });

                    if (!result.isConfirmed) return;
                    try {
                        const response = await fetch('/api/reward/log/delete', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ child: this.selectedChild, timestamp: log.timestamp, admin_token: this.adminToken })
                        });
                        const resultData = await response.json();
                        if (response.ok && resultData.success) {
                            await this.fetchData();
                            Swal.fire('삭제 완료', '최근 보상 기록을 삭제했습니다.', 'success');
                        } else {
                            Swal.fire('삭제 실패', resultData.message || resultData.detail || '엄빠 모드 로그인 상태를 확인해 주세요.', 'error');
                        }
                    } catch (error) {
                        Swal.fire('연결 확인', '저장 결과를 확인하지 못했어요. 새로고침하여 기록을 확인해 주세요.', 'error');
                    }
                },
                // 과목 추가
                async addSubject() {
                    const { value: name } = await Swal.fire({
                        title: `📂 [${this.selectedChild}] 과목 생성`,
                        input: 'text',
                        inputPlaceholder: '예: 📚 국어, 🎹 피아노, 📝 일기 등',
                        showCancelButton: true,
                        confirmButtonText: '추가',
                        cancelButtonText: '취소',
                        confirmButtonColor: '#10B981',
                        inputValidator: (value) => {
                            if (!value || !value.trim()) {
                                return '과목명을 입력해 주세요!';
                            }
                        }
                    });

                    if (name) {
                        const response = await fetch('/api/subject/add', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ child: this.selectedChild, name: name.trim(), goal_type: this.currentGoalType })
                        });
                        const result = await response.json();
                        if (result.success) {
                            this.fetchData();
                        } else {
                            Swal.fire('경고', result.message, 'warning');
                        }
                    }
                },
                // 과목 삭제
                async deleteSubject(name) {
                    const result = await Swal.fire({
                        title: '과목 삭제',
                        text: `[${name}] 안의 모든 숙제도 파괴됩니다. 삭제할까요?`,
                        icon: 'warning',
                        showCancelButton: true,
                        confirmButtonText: '네, 삭제',
                        cancelButtonText: '취소',
                        confirmButtonColor: '#EF4444'
                    });

                    if (result.isConfirmed) {
                        await fetch('/api/subject/delete', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ child: this.selectedChild, name, goal_type: this.currentGoalType })
                        });
                        this.fetchData();
                    }
                },
                // 숙제 추가
                async addTask(subjName) {
                    const { value: formValues } = await Swal.fire({
                        title: `➕ [${subjName}] 숙제 추가`,
                        html:
                            '<input id="swal-input-title" class="swal2-input w-full p-2 border rounded-xl" placeholder="숙제 내용 입력 (예: 일기 쓰기)">' +
                            '<div class="mt-3 flex items-center justify-between px-3 text-slate-500 font-bold text-xs"><label for="swal-input-reward">' + (this.currentGoalType === 'B' ? '완료 포인트:' : '완료 보상 시간(분):') + '</label>' +
                            '<input id="swal-input-reward" type="number" value="5" class="swal2-input w-24 p-1 border rounded-lg text-center"></div>',
                        focusConfirm: false,
                        showCancelButton: true,
                        confirmButtonText: '숙제 등록',
                        cancelButtonText: '취소',
                        confirmButtonColor: '#3B82F6',
                        preConfirm: () => {
                            const title = document.getElementById('swal-input-title').value;
                            const reward = document.getElementById('swal-input-reward').value;
                            if (!title || !title.trim()) {
                                Swal.showValidationMessage('숙제 내용을 적어야 해요!');
                                return false;
                            }
                            return { title: title.trim(), reward: parseInt(reward) || 5 };
                        }
                    });

                    if (formValues) {
                        await fetch('/api/task/add', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({
                                child: this.selectedChild,
                                subject: subjName,
                                title: formValues.title,
                                reward_minutes: formValues.reward,
                                goal_type: this.currentGoalType
                            })
                        });
                        this.fetchData();
                    }
                },
                // 완료 체크 요청 (아이 시점)
                async completeTask(subjName, taskIdx) {
                    const response = await fetch('/api/task/complete', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ child: this.selectedChild, subject: subjName, index: taskIdx, goal_type: this.currentGoalType })
                    });
                    const result = await response.json();
                    if (result.success) {
                        Swal.fire({
                            title: '도전 하나, 멋지게 해냈어! 🌱',
                            didOpen: () => this.celebrate(),
                            text: this.currentGoalType === 'B' ? '엄빠 안내소에 소식을 보냈어요. 승인하면 꿈의 포인트가 쌓여요!' : '엄빠 안내소에 소식을 보냈어요. 승인하면 신나는 자유 시간이 쌓여요!',
                            icon: 'success'
                        });
                        this.fetchData();
                    }
                },
                // 완료 최종 승인 (엄빠 전용 통합 알림판/개별 카드 공용 지원)
                async approveTask(childName, subjName, taskIdx, goalType = this.currentGoalType) {
                    const response = await fetch('/api/task/approve', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ child: childName, subject: subjName, index: taskIdx, goal_type: goalType, admin_token: this.adminToken })
                    });
                    const result = await response.json();
                    if (result.success) {
                        Swal.fire({
                            title: '최종 승인 완료! 👍',
                            text: `[${childName}] 의 약속한 ${goalType === 'B' ? '포인트' : '보상 자유 시간'}이 정상 가산되었습니다.`,
                            icon: 'success',
                            timer: 2000,
                            showConfirmButton: false
                        });
                        await this.fetchData();
                    } else {
                        Swal.fire('승인 실패', result.detail || result.message, 'error');
                    }
                },
                // 숙제 제거
                async deleteTask(subject, index) {
                    const result = await Swal.fire({
                        title: '숙제 삭제',
                        text: '정말 이 숙제를 삭제하시겠어요?',
                        icon: 'warning',
                        showCancelButton: true,
                        confirmButtonColor: '#DC2626',
                        cancelButtonColor: '#6B7280',
                        confirmButtonText: '삭제',
                        cancelButtonText: '취소'
                    });

                    if (result.isConfirmed) {
                        try {
                            const response = await fetch('/api/task/delete', {
                                method: 'POST',
                                headers: { 'Content-Type': 'application/json' },
                                body: JSON.stringify({
                                    child: this.selectedChild,
                                    subject: subject,
                                    index: index,
                                    goal_type: this.currentGoalType
                                })
                            });
                            const data = await response.json();
                            if (data.success) {
                                Swal.fire('삭제 완료!', '숙제가 성공적으로 삭제되었습니다.', 'success');
                                this.fetchData();
                            } else {
                                Swal.fire('삭제 실패', data.message, 'error');
                            }
                        } catch (error) {
                            console.error('숙제 삭제 에러:', error);
                            Swal.fire('오류 발생', '숙제 삭제 중 오류가 발생했습니다.', 'error');
                        }
                    }
                },
                // 자유시간 쿠폰 요청 신청 (아이 시점)
                async requestUseReward(minutes, name) {
                    const availableMinutes = this.activeChildData.reward_minutes - this.totalPendingMinutes;
                    if (availableMinutes < minutes) {
                        Swal.fire('시간이 부족해요 😭', '남은 시간 또는 이미 결제 대기중인 예약 시간이 부족합니다.', 'error');
                        return;
                    }

                    const result = await Swal.fire({
                        title: '쿠폰 사용 신청 🎫',
                        text: `[${name}] 쿠폰을 바꾸기 위해 엄빠에게 ${minutes}분 승인요청을 전송할까요?`,
                        icon: 'question',
                        showCancelButton: true,
                        confirmButtonText: '허락 요청하기',
                        cancelButtonText: '취소',
                        confirmButtonColor: '#EC4899'
                    });

                    if (result.isConfirmed) {
                        const response = await fetch('/api/reward/request', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ child: this.selectedChild, minutes, name })
                        });
                        const res = await response.json();
                        if (res.success) {
                            Swal.fire('요청 완료! ⏳', '엄빠의 스마트폰 알림 대기열로 즉시 전송되었습니다.', 'success');
                            this.fetchData();
                        }
                    }
                },
                // 커스텀 자유시간 직접 작성 신청
                async requestCustomReward() {
                    const { value: mins } = await Swal.fire({
                        title: '⚙️ 자유시간 직접 조율 신청',
                        input: 'number',
                        inputLabel: '신청하고 싶은 시간(분)을 입력해 주세요:',
                        inputPlaceholder: '예: 25, 35',
                        showCancelButton: true,
                        inputValidator: (value) => {
                            if (!value || isNaN(value) || parseInt(value) <= 0) {
                                return '1분 이상의 정수로 적어야 합니다!';
                            }
                        }
                    });

                    if (mins) {
                        const useMins = parseInt(mins);
                        const availableMinutes = this.activeChildData.reward_minutes - this.totalPendingMinutes;
                        
                        if (availableMinutes < useMins) {
                            Swal.fire('시간 부족 😭', `사용 가능한 보상 시간이 부족합니다. (대기 요청 포함)`, 'error');
                            return;
                        }

                        const { value: reason } = await Swal.fire({
                            title: '무엇을 하고 싶으신가요?',
                            input: 'text',
                            inputPlaceholder: '예: 보드게임 한 판 하기, 놀이터 다녀오기 등',
                            showCancelButton: true,
                            confirmButtonText: '요청 전송'
                        });

                        const finalReason = (reason && reason.trim()) ? reason.trim() : "자유시간 보상 신청";

                        const response = await fetch('/api/reward/request', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ child: this.selectedChild, minutes: useMins, name: finalReason })
                        });
                        const res = await response.json();
                        if (res.success) {
                            Swal.fire('신청 전송 성공! ⏳', `[${finalReason}] 승인 조율을 부모님께 요청했습니다.`, 'success');
                            this.fetchData();
                        }
                    }
                },
                // 쿠폰 사용 승인 허락 처리 (엄빠 전용)
                async approveRewardUse(childName, requestId) {
                    const response = await fetch('/api/reward/approve', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ child: childName, id: requestId })
                    });
                    const result = await response.json();
                    if (result.success) {
                        Swal.fire('허락 완료! 👍🎫', `[${childName}] 의 자유 시간 사용을 정상 승인 및 쿠폰 차감했습니다.`, 'success');
                        await this.fetchData();
                    } else {
                        Swal.fire('오류', result.message, 'error');
                    }
                },
                // 쿠폰 사용 거절 처리 (엄빠 전용)
                async rejectRewardUse(childName, requestId) {
                    const response = await fetch('/api/reward/reject', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ child: childName, id: requestId })
                    });
                    const result = await response.json();
                    if (result.success) {
                        Swal.fire('요청 거절', '해당 보상 사용 요청을 안전하게 반려(취소)시켰습니다.', 'info');
                        this.fetchData();
                    }
                },
                // UI 헬퍼
                getPendingCount(tasks) {
                    return tasks.filter(t => !t.completed).length;
                },
                getHeaderStyle(index) {
                    return this.headerColors[index % this.headerColors.length];
                },
                getBtnStyle(index) {
                    return this.btnColors[index % this.btnColors.length];
                },
                getTaskTextClass(task) {
                    if (task.completed && task.approved) {
                        return 'completed-task text-slate-400 line-through';
                    } else if (task.completed && !task.approved) {
                        return 'text-amber-500 italic';
                    }
                    return 'text-slate-700';
                }
            }
        }).mount('#app');
    </script>
</body>
</html>
"""

@app.get("/", response_class=HTMLResponse)
def read_root(request: Request):
    if request.query_params.get("desk") == "1":
        return HTML_TEMPLATE.replace('href="/island-assets/parent.webmanifest"',
                                     'href="/island-assets/tablet.webmanifest"')
    return HTML_TEMPLATE


@app.get("/parent-worker.js")
def parent_worker():
    return FileResponse(Path(__file__).parent / "static" / "parent-worker.js",
                        media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/api/parent-push/config")
def parent_push_config(authorization: str = Header(default="")):
    scheme, _, token = authorization.partition(" ")
    require_parent_session(token if scheme.lower() == "bearer" else "")
    return {"public_key": parent_push.public_key(DATA_FILE)}


@app.post("/api/parent-push/register")
def register_parent_push(req: ParentPushDeviceRequest):
    require_parent_session(req.admin_token)
    if not parent_push.allowed_endpoint(req.subscription.endpoint):
        raise HTTPException(status_code=400, detail="지원하지 않는 알림 서비스입니다.")
    if not parent_push.public_key(DATA_FILE):
        raise HTTPException(status_code=503, detail="서버에서 알림을 준비 중입니다.")
    parent_push.register(DATA_FILE, req.subscription)
    return {"success": True}


@app.post("/api/parent-push/remove")
def remove_parent_push(req: ParentPushRemoveRequest):
    require_parent_session(req.admin_token)
    parent_push.unregister(DATA_FILE, req.endpoint)
    return {"success": True}


def save_parent_request(data, background_tasks):
    if save_data(data) is False:
        return {"success": False, "message": "요청을 저장하지 못했어요. 다시 시도해 주세요."}
    if background_tasks is not None:
        background_tasks.add_task(parent_push.notify, DATA_FILE)
    return {"success": True}


def queue_desk_reward(child_name, item, day, title, goal_type, amount, background_tasks):
    data = load_data()
    child = data["children"].get(child_name)
    if child is None:
        return {"success": False, "message": "아이를 찾을 수 없어요."}
    for goal in ("A", "B"):
        for tasks in get_subjects(child, goal).values():
            if any(task.get("desk_item") == item and task.get("desk_day") == day for task in tasks):
                return {"success": False, "message": "오늘 이 할 일의 보상을 이미 요청했어요."}
    subjects = get_subjects(child, goal_type)
    subjects.setdefault("📅 현관 일정", []).append({
        "title": title,
        "reward_minutes": amount,
        "completed": True,
        "approved": False,
        "requested_at": time.time(),
        "desk_item": item,
        "desk_day": day,
    })
    return save_parent_request(data, background_tasks)


app.include_router(make_router(lambda: DATA_FILE, load_data, require_parent_session, queue_desk_reward))
 
@app.get("/api/data")
def get_data(child: str = ""):
    data = load_data()
    if child:
        if child not in data["children"]:
            return {"children": {}}
        return {"children": {child: data["children"][child]}}
    return data

@app.get("/api/children")
def get_children():
    data = load_data()
    return {"children": list(data["children"].keys())}

@app.post("/api/child/login")
def child_login(req: ChildLoginRequest):
    data = load_data()
    child = data["children"].get(req.child)
    if not child or req.pin != child.get("pin", "0000"):
        return {"success": False, "message": "아이 비밀번호가 올바르지 않습니다."}
    return {"success": True, "child": req.child, "goal_type": child.get("goal_type", "A")}

@app.post("/api/future-reward/request")
def request_future_reward(req: FutureRewardRequest, background_tasks: BackgroundTasks = None):
    data = load_data()
    child = data["children"].get(req.child)
    if not child or req.request_type not in {"현금", "주식"}:
        return {"success": False, "message": "유효하지 않은 요청입니다."}
    if child.get("points", 0) <= 0:
        return {"success": False, "message": "포인트를 모은 뒤 요청해 주세요."}
    if req.amount <= 0:
        return {"success": False, "message": "요청 금액은 1원 이상이어야 합니다."}
    requested_at = time.time()
    child.setdefault("future_reward_requests", []).append({
        "type": req.request_type,
        "amount": req.amount,
        "points": child.get("points", 0),
        "time": time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(requested_at)),
        "requested_at": requested_at
    })
    return save_parent_request(data, background_tasks)

@app.post("/api/future-reward/approve")
def approve_future_reward(req: FutureRewardActionRequest):
    data = load_data()
    child = data["children"].get(req.child)
    if not child:
        return {"success": False, "message": "존재하지 않는 아이입니다."}
    requests = child.get("future_reward_requests", [])
    if req.index < 0 or req.index >= len(requests):
        return {"success": False, "message": "유효하지 않은 요청입니다."}
    request = requests[req.index]
    if request.get("status") == "approved":
        return {"success": False, "message": "이미 지급 완료된 요청입니다."}
    approved_at = time.time()
    child.setdefault("used_rewards_today", []).insert(0, {
        "timestamp": approved_at,
        "time": time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(approved_at)),
        "requested_at": request.get("requested_at"),
        "approved_at": approved_at,
        "minutes": request.get("points", 0),
        "name": f"미래투자 {request.get('type', '보상')} 승인",
        "direction": 1,
        "unit": "points",
        "goal_type": "B"
    })
    child["future_reward_requests"].pop(req.index)
    save_data(data)
    return {"success": True}

@app.post("/api/future-reward/reject")
def reject_future_reward(req: FutureRewardActionRequest):
    data = load_data()
    child = data["children"].get(req.child)
    if not child:
        return {"success": False, "message": "존재하지 않는 아이입니다."}
    requests = child.get("future_reward_requests", [])
    if req.index < 0 or req.index >= len(requests):
        return {"success": False, "message": "유효하지 않은 요청입니다."}
    requests.pop(req.index)
    save_data(data)
    return {"success": True}

@app.post("/api/verify-pin")
def verify_pin(req: PinVerifyRequest):
    # 비밀번호는 기본 '1029'로 설정되어 있습니다. (원하는 비밀번호로 커스텀 가능)
    if req.pin == "1029":
        now = time.time()
        for token, expiry in list(ADMIN_SESSIONS.items()):
            if expiry <= now:
                del ADMIN_SESSIONS[token]
        token = secrets.token_urlsafe(32)
        ADMIN_SESSIONS[token] = now + 8 * 60 * 60
        return {"success": True, "admin_token": token}
    return {"success": False, "message": "비밀번호가 올바르지 않습니다!"}

@app.post("/api/child/add")
def add_child(req: ChildRequest):
    data = load_data()
    name = req.name.strip()
    if not name:
        return {"success": False, "message": "올바른 이름을 넣어주세요."}
    if name in data["children"]:
        return {"success": False, "message": "이미 같은 이름의 자녀가 존재합니다!"}
    
    # 신규 자녀 빈 구성 생성
    data["children"][name] = {
        "pin": "0000",
        "goal_type": "A",
        "points": 0,
        "point_goal": 159000,
        "future_reward_requests": [],
        "reward_minutes": 0,
        "subjects_a": {
            "📖 국어": [],
            "🧮 수학": [],
            "🔤 영어": []
        },
        "subjects_b": {},
        "pending_rewards": [],
        "used_rewards_today": []
    }
    save_data(data)
    return {"success": True}

@app.post("/api/child/delete")
def delete_child(req: ChildRequest):
    data = load_data()
    name = req.name.strip()
    if name in data["children"]:
        del data["children"][name]
        save_data(data)
        return {"success": True}
    return {"success": False, "message": "존재하지 않는 자녀입니다."}

@app.post("/api/subject/add")
def add_subject(req: SubjectRequest):
    data = load_data()
    child = req.child
    name = req.name.strip()
    if not name:
        return {"success": False, "message": "과목명을 입력해 주세요."}
    if child not in data["children"]:
        return {"success": False, "message": "존재하지 않는 아이입니다."}
    subjects = get_subjects(data["children"][child], req.goal_type)
    if name in subjects:
        return {"success": False, "message": "이미 생성되어 있는 과목입니다!"}
    
    subjects[name] = []
    save_data(data)
    return {"success": True}

@app.post("/api/subject/delete")
def delete_subject(req: SubjectRequest):
    data = load_data()
    child = req.child
    name = req.name.strip()
    if child in data["children"]:
        subjects = get_subjects(data["children"][child], req.goal_type)
        if name not in subjects:
            return {"success": False, "message": "유효하지 않은 요청입니다."}
        del subjects[name]
        save_data(data)
        return {"success": True}
    return {"success": False, "message": "유효하지 않은 요청입니다."}

@app.post("/api/task/add")
def add_task(req: TaskAddRequest):
    data = load_data()
    child = req.child
    subject = req.subject
    title = req.title.strip()
    if not title:
        return {"success": False, "message": "숙제 내용을 입력해 주세요."}
    if req.reward_minutes <= 0:
        return {"success": False, "message": "보상은 1 이상 입력해 주세요."}
    if child not in data["children"]:
        return {"success": False, "message": "존재하지 않는 아이입니다."}
    subjects = get_subjects(data["children"][child], req.goal_type)
    if subject not in subjects:
        return {"success": False, "message": "존재하지 않는 과목입니다."}
    
    subjects[subject].append({
        "title": title,
        "completed": False,
        "approved": False,
        "reward_minutes": req.reward_minutes
    })
    save_data(data)
    return {"success": True}

@app.post("/api/task/complete")
def complete_task(req: TaskActionRequest, background_tasks: BackgroundTasks = None):
    data = load_data()
    child = req.child
    subject = req.subject
    index = req.index
    if child not in data["children"] or subject not in get_subjects(data["children"][child], req.goal_type):
        return {"success": False, "message": "정보를 조회할 수 없습니다."}
    
    tasks = get_subjects(data["children"][child], req.goal_type)[subject]
    if index < 0 or index >= len(tasks):
        return {"success": False, "message": "인덱스 범위를 초과했습니다."}
    if tasks[index].get("completed"):
        return {"success": False, "message": "이미 완료 신청한 숙제입니다."}

    tasks[index]["completed"] = True
    tasks[index]["approved"] = False
    tasks[index]["requested_at"] = time.time()
    return save_parent_request(data, background_tasks)

@app.post("/api/task/approve")
def approve_task(req: TaskActionRequest):
    data = load_data()
    child = req.child
    subject = req.subject
    index = req.index
    if child not in data["children"] or subject not in get_subjects(data["children"][child], req.goal_type):
        return {"success": False, "message": "정보를 조회할 수 없습니다."}
    
    tasks = get_subjects(data["children"][child], req.goal_type)[subject]
    if index < 0 or index >= len(tasks):
        return {"success": False, "message": "유효하지 않은 번호입니다."}
    
    task = tasks[index]
    if "desk_item" in task:
        require_parent_session(req.admin_token)
    if task["completed"] and not task["approved"]:
        reward_minutes = task.get("reward_minutes", 5)
        if not isinstance(reward_minutes, int) or reward_minutes <= 0:
            return {"success": False, "message": "숙제 보상 값이 올바르지 않습니다."}
        approved_at = time.time()
        task["approved"] = True
        task["approved_at"] = approved_at
        child_info = data["children"][child]
        if req.goal_type == "B":
            child_info["points"] = child_info.get("points", 0) + reward_minutes
        else:
            child_info["reward_minutes"] += reward_minutes
        local_time = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(approved_at))
        child_info.setdefault("used_rewards_today", []).insert(0, {
            "timestamp": approved_at,
            "time": local_time,
            "requested_at": task.get("requested_at"),
            "approved_at": approved_at,
            "minutes": reward_minutes,
            "name": f"숙제 승인: {task['title']}",
            "direction": 1,
            "unit": "points" if req.goal_type == "B" else "minutes",
            "goal_type": req.goal_type
        })
        save_data(data)
        return {"success": True}
    return {"success": False, "message": "승인 가능한 항목이 아닙니다."}

@app.post("/api/task/delete")
def delete_task(req: TaskActionRequest):
    data = load_data()
    child = req.child
    subject = req.subject
    index = req.index
    if child in data["children"] and subject in get_subjects(data["children"][child], req.goal_type):
        tasks = get_subjects(data["children"][child], req.goal_type)[subject]
        if 0 <= index < len(tasks):
            tasks.pop(index)
            save_data(data)
            return {"success": True}
    return {"success": False, "message": "유효하지 않은 번호입니다."}

@app.post("/api/reward/request")
def request_reward(req: RewardUseRequest, background_tasks: BackgroundTasks = None):
    data = load_data()
    child = req.child
    if child not in data["children"]:
        return {"success": False, "message": "존재하지 않는 아이입니다."}
    if req.minutes <= 0:
        return {"success": False, "message": "사용 시간은 1분 이상이어야 합니다."}
    if not req.name.strip():
        return {"success": False, "message": "사용할 보상 내용을 입력해 주세요."}
    
    child_info = data["children"][child]
    pending_rewards = child_info.setdefault("pending_rewards", [])
    total_pending = sum(item.get("minutes", 0) for item in pending_rewards)
    available_mins = child_info["reward_minutes"] - total_pending
    
    if available_mins < req.minutes:
        return {"success": False, "message": "사용 가능한 칭찬 보상 시간이 부족합니다."}
    
    new_request = {
        "id": time.time(),
        "minutes": req.minutes,
        "name": req.name
    }
    new_request["requested_at"] = new_request["id"]
    pending_rewards.append(new_request)
    return save_parent_request(data, background_tasks)

@app.post("/api/reward/adjust")
def adjust_reward(req: RewardAdjustRequest):
    data = load_data()
    child = req.child
    if child not in data["children"]:
        return {"success": False, "message": "존재하지 않는 아이입니다."}
    if req.minutes == 0:
        return {"success": False, "message": "0이 아닌 정수로 입력해 주세요."}

    child_info = data["children"][child]
    if req.goal_type == "B":
        new_total = child_info.get("points", 0) + req.minutes
    else:
        new_total = child_info["reward_minutes"] + req.minutes
    if new_total < 0:
        return {"success": False, "message": f"{'포인트' if req.goal_type == 'B' else '보상 시간'}은 0보다 작아질 수 없습니다."}

    if req.goal_type == "B":
        child_info["points"] = new_total
    else:
        child_info["reward_minutes"] = new_total
    local_time = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(time.time()))
    child_info.setdefault("used_rewards_today", []).insert(0, {
        "timestamp": time.time(),
        "time": local_time,
        "minutes": req.minutes,
        "name": req.reason.strip() or "엄빠 수동 조정",
        "direction": 1,
        "unit": "points" if req.goal_type == "B" else "minutes",
        "goal_type": req.goal_type
    })
    save_data(data)
    return {"success": True, "minutes": req.minutes, "reward_minutes": new_total, "points": new_total if req.goal_type == "B" else child_info.get("points", 0)}

@app.post("/api/reward/log/edit")
def edit_reward_log(req: RewardLogEditRequest):
    if ADMIN_SESSIONS.get(req.admin_token, 0) <= time.time():
        raise HTTPException(status_code=403, detail="엄빠 모드로 다시 로그인해 주세요.")
    if not req.name.strip() or req.direction not in (1, -1):
        return {"success": False, "message": "내용과 기록 종류를 확인해 주세요."}
    data = load_data()
    child = data["children"].get(req.child)
    if child is None:
        return {"success": False, "message": "아이를 찾을 수 없습니다."}
    log = next((item for item in child.get("used_rewards_today", []) if item.get("timestamp") == req.timestamp), None)
    if log is None:
        return {"success": False, "message": "수정할 기록을 찾을 수 없습니다."}
    if log["minutes"] != req.original_minutes or log["name"] != req.original_name:
        return {"success": False, "message": "다른 화면에서 기록이 바뀌었어요. 새로고침 후 다시 수정해 주세요."}
    direction = reward_log_direction(log)
    if direction is not None and direction != req.direction:
        return {"success": False, "message": "기록의 보상 종류는 바꿀 수 없습니다."}
    if req.direction == -1 and req.minutes < 0:
        return {"success": False, "message": "쿠폰 사용량은 0 이상이어야 합니다."}
    is_points = log.get("unit") == "points" or (not log.get("unit") and log.get("goal_type") == "B")
    balance_key = "points" if is_points else "reward_minutes"
    new_balance = child.get(balance_key, 0) + (req.minutes - log["minutes"]) * req.direction
    if new_balance < 0:
        return {"success": False, "message": "수정 후 잔액이 0보다 작아져요. 수량을 확인해 주세요."}
    child[balance_key] = new_balance
    log.update(name=req.name.strip(), minutes=req.minutes, direction=req.direction,
               unit="points" if is_points else "minutes", goal_type="B" if is_points else "A")
    save_data(data)
    return {"success": True}

@app.post("/api/reward/log/delete")
def delete_reward_log(req: RewardLogDeleteRequest):
    if ADMIN_SESSIONS.get(req.admin_token, 0) <= time.time():
        raise HTTPException(status_code=403, detail="엄빠 모드로 다시 로그인해 주세요.")
    data = load_data()
    child = req.child
    if child not in data["children"]:
        return {"success": False, "message": "존재하지 않는 아이입니다."}

    child_info = data["children"][child]
    logs = child_info.get("used_rewards_today", [])
    matching_index = next(
        (index for index, log in enumerate(logs) if log.get("timestamp") == req.timestamp),
        None
    )
    if matching_index is None:
        return {"success": False, "message": "삭제할 최근 기록을 찾을 수 없습니다."}

    logs.pop(matching_index)
    save_data(data)
    return {"success": True}

@app.post("/api/reward/approve")
def approve_reward(req: RewardActionRequest):
    data = load_data()
    child = req.child
    req_id = req.id
    if child not in data["children"]:
        return {"success": False, "message": "존재하지 않는 아이입니다."}
    
    child_info = data["children"][child]
    request_item = next((item for item in child_info["pending_rewards"] if item["id"] == req_id), None)
    if not request_item:
        return {"success": False, "message": "해당 요청 건을 찾을 수 없습니다."}
    
    if child_info["reward_minutes"] < request_item["minutes"]:
        return {"success": False, "message": "칭찬 잔여 분량이 소진되어 승인할 수 없습니다."}
    
    # 시간 최종 차감
    child_info["reward_minutes"] -= request_item["minutes"]
    
    # [새 기능] Daily(오늘의 사용 목록) 기록 리스트에 데이터 주입
    approved_at = time.time()
    local_time = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(approved_at))
    log_item = {
        "timestamp": approved_at,
        "time": local_time,
        "requested_at": request_item.get("requested_at", request_item["id"]),
        "approved_at": approved_at,
        "minutes": request_item["minutes"],
        "name": request_item["name"],
        "direction": -1,
        "unit": "minutes",
        "goal_type": "A"
    }
    if "used_rewards_today" not in child_info:
        child_info["used_rewards_today"] = []
    child_info["used_rewards_today"].insert(0, log_item) # 최신 로그가 맨 위로 오도록 함
    
    # 대기 목록에서 지우기
    child_info["pending_rewards"] = [item for item in child_info["pending_rewards"] if item["id"] != req_id]
    save_data(data)
    return {"success": True}

@app.post("/api/reward/reject")
def reject_reward(req: RewardActionRequest):
    data = load_data()
    child = req.child
    req_id = req.id
    if child in data["children"]:
        child_info = data["children"][child]
        child_info["pending_rewards"] = [item for item in child_info["pending_rewards"] if item["id"] != req_id]
        save_data(data)
        return {"success": True}
    return {"success": False, "message": "요청 거절 실패."}

def get_local_ip():
    """서버컴퓨터의 현재 공유기 로컬 IP 주소를 자동 검출합니다."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

if __name__ == "__main__":
    import uvicorn
    port = 8000
    local_ip = get_local_ip()
    
    print("=" * 70)
    print("🎈 [다자녀 전용 스스로 숙제방] 공유 웹 서버 기동 완료!")
    print(f"🏠 PC(서버)에서 직접 열 때: http://localhost:{port}")
    print(f"📱 스마트폰/태블릿(엄마, 아빠, 아이들) 접속용 주소:")
    print(f"👉 http://{local_ip}:{port}")
    print("=" * 70)
    
    uvicorn.run(app, host="0.0.0.0", port=port)
