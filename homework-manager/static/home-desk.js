(() => {
    const weekdays = ['일', '월', '화', '수', '목', '금', '토'];
    const dateInput = new Intl.DateTimeFormat('en-CA', {
        timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit'
    });
    const currentDay = () => {
        const parts = Object.fromEntries(dateInput.formatToParts(new Date()).map(part => [part.type, part.value]));
        return [parts.year, parts.month, parts.day].join('-');
    };
    const eventTime = new Intl.DateTimeFormat('ko-KR', {
        timeZone: 'Asia/Seoul', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'
    });
    const DeskTaskList = {
        props: { tasks: Array, actionable: Boolean, busy: Boolean },
        emits: ['check', 'reward'],
        data() {
            return { rewardItem: null, rewardGoal: 'A', rewardAmount: '' };
        },
        computed: {
            rewardValid() {
                const amount = Number(this.rewardAmount);
                return Number.isInteger(amount) && amount >= 1 && amount <= 1000000;
            }
        },
        watch: {
            tasks(tasks) {
                if (this.rewardItem !== null && !tasks.some(task => task.id === this.rewardItem && task.reward_allowed && !task.reward_status)) {
                    this.rewardItem = null;
                }
            }
        },
        methods: {
            chooseReward(task, checked) {
                this.rewardItem = checked ? task.id : null;
                this.rewardGoal = 'A';
                this.rewardAmount = '';
                if (checked && !task.done) this.$emit('check', task);
            },
            sendReward(task) {
                if (!this.rewardValid || !task.done || this.busy) return;
                this.$emit('reward', task, this.rewardGoal, Number(this.rewardAmount));
            }
        },
        template: `
            <ul class="desk-task-list">
                <li v-for="task in tasks" :key="task.id" :class="{ done: task.done, 'desk-task-wide': task.title.length >= 16 }">
                    <button v-if="actionable" type="button" class="desk-task-check" :aria-pressed="task.done"
                        :disabled="busy" @click="$emit('check', task)">
                        <span aria-hidden="true">{{ task.done ? '✓' : '○' }}</span><span>{{ task.title }}</span>
                    </button>
                    <span v-else>{{ task.title }}</span>
                    <small v-if="task.reward_status" class="desk-reward-state">{{ task.reward_status === 'approved' ? '승인 완료' : '승인 대기' }}</small>
                    <label v-else-if="actionable && task.reward_allowed" class="desk-reward-toggle">
                        <input type="checkbox" :checked="rewardItem === task.id" :disabled="busy"
                            :aria-label="task.title + ' 보상 요청'" @change="chooseReward(task, $event.target.checked)">
                        보상 요청
                    </label>
                    <form v-if="actionable && task.reward_allowed && !task.reward_status && rewardItem === task.id" class="desk-form desk-reward-form" @submit.prevent="sendReward(task)">
                        <label>보상 종류
                            <select v-model="rewardGoal" :disabled="busy">
                                <option value="A">숙제방 시간</option>
                                <option value="B">미래투자 포인트</option>
                            </select>
                        </label>
                        <label>{{ rewardGoal === 'B' ? '요청할 포인트' : '요청할 시간(분)' }}
                            <input v-model="rewardAmount" type="number" inputmode="numeric" min="1" max="1000000" step="1" required :disabled="busy">
                        </label>
                        <button type="submit" class="desk-primary" :disabled="busy || !task.done || !rewardValid">승인 요청 보내기</button>
                    </form>
                </li>
            </ul>`
    };

    window.HomeDesk = {
        components: { DeskTaskList },
        props: { children: Array, initialChild: String, adminToken: String },
        emits: ['close', 'open-island'],
        data() {
            const today = currentDay();
            return {
                child: this.initialChild || '', selectedDay: today, today, days: {}, history: [],
                loading: false, busy: false, message: '',
                showCalendar: !!this.adminToken, todayByChild: {}, checklistDay: '',
                fetchVersion: 0, dayTitle: '', weeklyTitle: '', selectedWeekdays: [], rules: [],
                dateRewardAllowed: false, weeklyRewardAllowed: false,
                scheduleEditor: '', registrationDay: today, editingDate: null,
                editingRule: null,
                timer: null,
                doorStatus: {}, undoTimers: new Map(),
                weekdays, actions: [
                    { icon: '🏠', status: '귀가' },
                    { icon: '🎒', status: '잠시 들름' },
                    { icon: '👟', status: '외출' }
                ]
            };
        },
        computed: {
            doorChildren() {
                const order = name => name.includes('지유') ? 0 : name.includes('지안') ? 1 : 2;
                return [...(this.children || [])].sort((a, b) => order(a) - order(b));
            },
            monthKey() { return this.selectedDay.slice(0, 7); },
            monthLabel() {
                const [year, month] = this.monthKey.split('-').map(Number);
                return year + '년 ' + month + '월';
            },
            dayLabel() {
                const [year, month, number] = this.selectedDay.split('-').map(Number);
                const weekday = new Date(Date.UTC(year, month - 1, number)).getUTCDay();
                return month + '월 ' + number + '일 ' + weekdays[weekday] + '요일';
            },
            cells() {
                const [year, month] = this.monthKey.split('-').map(Number);
                const blanks = new Date(Date.UTC(year, month - 1, 1)).getUTCDay();
                const count = new Date(Date.UTC(year, month, 0)).getUTCDate();
                return [
                    ...Array.from({ length: blanks }, (_, index) => ({ key: 'empty-' + index })),
                    ...Array.from({ length: count }, (_, index) => {
                        const key = this.monthKey + '-' + String(index + 1).padStart(2, '0');
                        return { key, day: index + 1, tasks: this.days[key] || [] };
                    })
                ];
            },
            dayTasks() { return this.days[this.selectedDay] || []; },
            dayGroups() {
                return [
                    { key: 'weekly', label: '정기적인 할 일', tasks: this.dayTasks.filter(task => task.weekly) },
                    { key: 'date', label: '이 날짜에만 하는 일', tasks: this.dayTasks.filter(task => !task.weekly) }
                ];
            },
            todayCards() {
                return this.doorChildren.map(name => {
                    const tasks = this.checklistDay === this.today ? this.todayByChild[name] || [] : [];
                    return { name, tasks: [...tasks].sort((a, b) => Number(a.done) - Number(b.done)),
                        remaining: tasks.filter(task => !task.done).length };
                });
            }
        },
        watch: {
            children: {
                immediate: true,
                handler(names) {
                    if (!names?.includes(this.child)) this.selectChild(names?.[0] || '');
                }
            },
            monthKey() {
                this.days = {};
                this.load();
            }
        },
        mounted() {
            if (this.child) this.load();
            this.timer = setInterval(this.refreshSchedule, 15000);
            document.addEventListener('visibilitychange', this.refreshSchedule);
        },
        beforeUnmount() {
            clearInterval(this.timer);
            document.removeEventListener('visibilitychange', this.refreshSchedule);
            for (const timer of this.undoTimers.values()) clearTimeout(timer);
            this.fetchVersion++;
        },
        methods: {
            eventTime(value) { return eventTime.format(new Date(value)); },
            refreshSchedule() {
                if (document.hidden || this.busy || this.loading || !this.child) return;
                const previousMonth = this.monthKey;
                const now = currentDay();
                if (this.selectedDay === this.today && now !== this.today) this.selectedDay = now;
                this.today = now;
                if (this.monthKey === previousMonth) this.load({ background: true });
            },
            clearSelectedChildData() {
                this.days = {};
                this.history = [];
                this.rules = [];
                this.fetchVersion++;
                this.loading = false;
                this.message = '';
            },
            selectChild(name) {
                if (this.busy || this.child === name) return;
                this.resetCalendar(name);
                this.load();
            },
            resetCalendar(name) {
                this.clearSelectedChildData();
                this.child = name;
                this.selectedDay = this.today;
                this.resetDate();
                this.resetWeekly();
                this.scheduleEditor = '';
            },
            shiftMonth(offset) {
                const [year, month] = this.monthKey.split('-').map(Number);
                const first = new Date(Date.UTC(year, month - 1 + offset, 1)).toISOString().slice(0, 10);
                this.selectedDay = first.slice(0, 7) === this.today.slice(0, 7) ? this.today : first;
            },
            async api(path, method = 'GET', body) {
                const response = await fetch('/api/home-desk' + path, {
                    method, cache: 'no-store',
                    headers: {
                        'Content-Type': 'application/json',
                        ...(this.adminToken ? { Authorization: 'Bearer ' + this.adminToken } : {})
                    },
                    ...(body ? { body: JSON.stringify(body) } : {})
                });
                const result = await response.json();
                if (!response.ok) {
                    const error = new Error(typeof result.detail === 'string' ? result.detail : '잠시 후 다시 시도해 주세요.');
                    error.status = response.status;
                    throw error;
                }
                return result;
            },
            async load({ background = false } = {}) {
                if (!this.child && !this.doorChildren.length) return;
                const version = ++this.fetchVersion;
                if (!background) this.loading = true;
                try {
                    if (!this.showCalendar) {
                        const day = this.today;
                        const schedules = await Promise.all(this.doorChildren.map(async name => {
                            const query = new URLSearchParams({ child: name, month: day });
                            const result = await this.api('/month?' + query);
                            return [name, result.days[day] || []];
                        }));
                        if (version === this.fetchVersion) {
                            this.todayByChild = Object.fromEntries(schedules);
                            this.checklistDay = day;
                        }
                        return;
                    }
                    const query = new URLSearchParams({
                        child: this.child, month: this.monthKey + '-01', family: !!this.adminToken,
                        manage: this.scheduleEditor === 'weekly'
                    });
                    const result = await this.api('/month?' + query);
                    if (version !== this.fetchVersion) return;
                    this.days = result.days;
                    this.history = result.history;
                    this.rules = result.rules || [];
                } catch (error) {
                    if (background || version !== this.fetchVersion) return;
                    this.message = error.message;
                } finally {
                    if (!background && version === this.fetchVersion) this.loading = false;
                }
            },
            async openCalendar(name) {
                if (this.busy) return;
                this.resetCalendar(name);
                this.showCalendar = true;
                await this.$nextTick();
                this.$refs.boardContent?.scrollTo({ top: 0, behavior: 'instant' });
                this.$refs.calendarBack?.focus();
                await this.load();
            },
            async closeCalendar() {
                if (this.busy) return;
                const cardIndex = this.doorChildren.indexOf(this.child);
                this.showCalendar = false;
                this.scheduleEditor = '';
                this.clearSelectedChildData();
                await this.$nextTick();
                this.$refs.boardContent?.scrollTo({ top: 0, behavior: 'instant' });
                this.$refs.boardContent?.querySelector('#desk-calendar-' + cardIndex)?.focus();
                await this.load();
            },
            async run(action) {
                if (this.busy) return;
                this.busy = true;
                this.message = '';
                try {
                    await action();
                    await this.load();
                } catch (error) {
                    this.message = error.message;
                } finally {
                    this.busy = false;
                }
            },
            async record(child, status) {
                if (this.doorStatus[child]?.busy || this.doorStatus[child]?.token) return;
                this.doorStatus[child] = { busy: true, message: '기록하는 중이에요.' };
                try {
                    const result = await this.api('/attendance', 'POST', { child, status });
                    if (!result.recorded) {
                        this.doorStatus[child] = { message: '방금 같은 기록을 남겼어요.' };
                        return;
                    }
                    this.doorStatus[child] = { token: result.undo_token, message: status + ' · 곧 알림을 보내요.' };
                    this.undoTimers.set(child, setTimeout(() => {
                        this.undoTimers.delete(child);
                        this.doorStatus[child] = { message: status + ' 기록을 남겼어요.' };
                        if (this.child === child) this.load();
                    }, result.undo_seconds * 1000));
                } catch (error) {
                    this.doorStatus[child] = { message: error.message };
                }
            },
            async undoAttendance(child) {
                const record = this.doorStatus[child];
                if (!record?.token || record.busy) return;
                record.busy = true;
                try {
                    await this.api('/attendance/undo', 'POST', { token: record.token });
                    this.doorStatus[child] = { message: '기록을 취소했어요.' };
                    clearTimeout(this.undoTimers.get(child));
                    this.undoTimers.delete(child);
                } catch (error) {
                    if (error.status === 409) {
                        clearTimeout(this.undoTimers.get(child));
                        this.undoTimers.delete(child);
                        this.doorStatus[child] = { message: error.message };
                    } else if (this.doorStatus[child] === record) {
                        record.busy = false;
                        record.message = '취소하지 못했어요. 다시 눌러 주세요.';
                    }
                }
            },
            check(task, child = this.child, day = this.selectedDay) {
                return this.run(() => this.api('/check', 'POST', {
                    child, day, item: task.id, done: !task.done
                }));
            },
            resetWeekly() {
                this.editingRule = null;
                this.weeklyTitle = '';
                this.weeklyRewardAllowed = false;
                this.selectedWeekdays = [];
            },
            async openScheduleEditor(kind) {
                if (this.busy) return;
                if (this.scheduleEditor === kind) {
                    await this.closeScheduleEditor();
                    return;
                }
                this.busy = true;
                try {
                    this.scheduleEditor = kind;
                    if (kind === 'date') this.registrationDay = this.selectedDay;
                    await this.load();
                } finally {
                    this.busy = false;
                }
                await this.$nextTick();
                if (kind === 'weekly') this.$refs.weeklyTitle?.focus();
                else this.$refs.registrationDay?.focus();
            },
            async closeScheduleEditor() {
                const trigger = this.scheduleEditor === 'weekly' ? 'weeklyTrigger' : 'dateTrigger';
                this.scheduleEditor = '';
                this.message = '';
                await this.$nextTick();
                if (this.adminToken) {
                    this.$refs[trigger]?.focus();
                } else {
                    this.$refs.boardContent?.scrollTo({ top: 0, behavior: 'instant' });
                    this.$refs[trigger]?.focus({ preventScroll: true });
                }
            },
            selectDay(day) {
                this.selectedDay = day;
                if (this.scheduleEditor === 'date') this.resetDate();
            },
            resetDate() {
                this.registrationDay = this.selectedDay;
                this.dayTitle = '';
                this.dateRewardAllowed = false;
                this.editingDate = null;
            },
            async editDate(task) {
                this.editingDate = task.id;
                this.registrationDay = this.selectedDay;
                this.dayTitle = task.title;
                this.dateRewardAllowed = task.reward_allowed;
                await this.$nextTick();
                this.$refs.dayTitle?.focus();
            },
            async editWeekly(rule) {
                this.editingRule = rule.id;
                this.weeklyTitle = rule.title;
                this.weeklyRewardAllowed = rule.reward_allowed;
                this.selectedWeekdays = [...rule.weekdays];
                await this.$nextTick();
                this.$refs.weeklyTitle?.focus();
            },
            requestReward(task, goalType, amount, child = this.child, day = this.selectedDay) {
                return this.run(async () => {
                    await this.api('/reward', 'POST', {
                        child, item: task.id, day, goal_type: goalType, amount
                    });
                    this.message = '보상을 요청했어요. 엄빠의 승인을 기다리고 있어요.';
                });
            },
            addDay() {
                const title = this.dayTitle.trim();
                if (!title || !this.registrationDay) return;
                return this.run(async () => {
                    const payload = { child: this.child, title, day: this.registrationDay, reward_allowed: this.dateRewardAllowed };
                    if (this.editingDate !== null) {
                        await this.api('/schedule/' + this.editingDate + '/date', 'PUT', payload);
                        this.message = '날짜별 일정을 수정했어요.';
                    } else {
                        await this.api('/schedule', 'POST', payload);
                        this.message = '날짜별 할 일을 추가했어요.';
                    }
                    this.selectedDay = this.registrationDay;
                    this.resetDate();
                });
            },
            saveWeekly() {
                const title = this.weeklyTitle.trim();
                if (!title || !this.selectedWeekdays.length) return;
                return this.run(async () => {
                    const payload = { child: this.child, title, weekdays: this.selectedWeekdays, reward_allowed: this.weeklyRewardAllowed };
                    if (this.editingRule !== null) {
                        await this.api('/schedule/' + this.editingRule + '/weekly', 'PUT', payload);
                        this.message = '정기 일정을 수정했어요.';
                    } else {
                        await this.api('/schedule', 'POST', { ...payload, day: this.today, weekly: true });
                        this.message = '정기 일정을 등록했어요.';
                    }
                    this.resetWeekly();
                });
            },
            remove(task) {
                return this.run(async () => {
                    const result = await Swal.fire({
                        title: '일정을 삭제할까요?',
                        text: task.weekly ? '이 반복 일정과 연결된 체크 기록이 모두 지워져요.' : task.title,
                        showCancelButton: true, confirmButtonText: '삭제', cancelButtonText: '취소'
                    });
                    if (!result.isConfirmed) return;
                    await this.api('/schedule/' + task.id + '?' + new URLSearchParams({child: this.child}), 'DELETE');
                    if (this.editingRule === task.id) this.resetWeekly();
                    if (this.editingDate === task.id) this.resetDate();
                    this.message = '일정을 삭제했어요.';
                });
            }
        },
        template: `
            <section class="home-desk" :class="{ 'desk-tablet': !adminToken }" id="home-desk" aria-label="현관 보드">
                <div ref="boardContent" class="desk-board-content">
                <div class="desk-heading">
                    <h2>{{ adminToken ? '🏡 현관 기록과 일정 관리' : showCalendar ? child + ' 달력' : '🏡 우리 집 현관' }}</h2>
                    <button v-if="adminToken" type="button" @click="$emit('close')" :disabled="busy">닫기</button>
                    <button v-else-if="showCalendar" ref="calendarBack" type="button" class="desk-calendar-toggle"
                        :disabled="busy" @click="closeCalendar">← 오늘 할 일로</button>
                </div>
                <div v-if="!showCalendar" class="desk-door-cards" aria-label="아이별 현관 기록">
                    <section v-for="name in doorChildren" :key="name" class="desk-door-card">
                        <h3>{{ name }}</h3>
                        <div class="desk-actions">
                            <button v-for="action in actions" :key="action.status" type="button"
                                :aria-label="name + ' ' + action.status"
                                :disabled="!!(doorStatus[name]?.busy || doorStatus[name]?.token)" @click="record(name, action.status)">
                                <span aria-hidden="true">{{ action.icon }}</span><strong>{{ action.status }}</strong>
                            </button>
                        </div>
                        <div v-if="doorStatus[name]" class="desk-door-feedback">
                            <p role="status">{{ doorStatus[name].message }}</p>
                            <button v-if="doorStatus[name].token" type="button" :disabled="doorStatus[name].busy"
                                @click="undoAttendance(name)">↶ 되돌리기</button>
                        </div>
                    </section>
                </div>
                <p v-if="message" class="desk-message" role="status">{{ message }}</p>
                <section v-if="!showCalendar" class="desk-overview" aria-labelledby="desk-today-heading">
                    <h3 id="desk-today-heading">오늘 할 일</h3>
                    <div class="desk-today-columns">
                        <section v-for="(card, index) in todayCards" :key="card.name" class="desk-today-card" :aria-label="card.name + ' 오늘 할 일'">
                            <div class="desk-today-card-heading">
                                <div class="desk-today-card-summary">
                                    <h4>{{ card.name }}</h4>
                                    <span v-if="card.tasks.length" :class="{ 'desk-today-remaining': card.remaining }">
                                        {{ card.remaining ? card.remaining + '개 남음' : '모두 완료 ✓' }}
                                    </span>
                                </div>
                                <button :id="'desk-calendar-' + index" type="button" class="desk-calendar-toggle"
                                    :aria-label="card.name + ' 달력 보기'" :disabled="busy" @click="openCalendar(card.name)">📅 달력 보기</button>
                            </div>
                            <div class="desk-today-items">
                                <desk-task-list v-if="card.tasks.length" :key="today" :tasks="card.tasks" actionable :busy="busy"
                                    @check="task => check(task, card.name, today)"
                                    @reward="(task, goal, amount) => requestReward(task, goal, amount, card.name, today)"></desk-task-list>
                                <p v-else class="desk-today-empty">{{ loading && (checklistDay !== today || !(card.name in todayByChild)) ? '불러오는 중이에요.' : '오늘 등록된 할 일이 없어요.' }}</p>
                            </div>
                        </section>
                    </div>
                </section>
                <template v-else>
                <div class="desk-toolbar">
                <div v-if="adminToken" class="desk-children" aria-label="일정 아이 선택">
                    <button v-for="name in children" :key="name" type="button" :aria-pressed="name === child"
                        :disabled="busy" @click="selectChild(name)">{{ name }}</button>
                </div>
                <div v-if="child" class="desk-editor-actions" aria-label="일정 추가">
                    <button ref="weeklyTrigger" type="button" class="desk-primary" :disabled="busy" :aria-expanded="scheduleEditor === 'weekly'"
                        aria-controls="desk-weekly-panel" @click="openScheduleEditor('weekly')">＋ 정기적인 일 추가</button>
                    <button ref="dateTrigger" type="button" class="desk-primary desk-date-action" :disabled="busy" :aria-expanded="scheduleEditor === 'date'"
                        aria-controls="desk-date-panel" @click="openScheduleEditor('date')">＋ 특정 날짜 할 일 추가</button>
                </div>
                </div>
                <div v-if="adminToken" class="desk-history">
                    <strong>오늘의 현관 기록</strong>
                    <p v-if="history.length" class="desk-history-latest">
                        {{ history[0].child }} · {{ history[0].status }}
                        <time :datetime="history[0].recorded_at">{{ eventTime(history[0].recorded_at) }}</time>
                    </p>
                    <p v-else-if="!loading">오늘 기록이 없어요.</p>
                    <details v-if="history.length > 1">
                        <summary>오늘 기록 더 보기 ({{ history.length - 1 }}건)</summary>
                        <ul>
                            <li v-for="event in history.slice(1)" :key="event.id">
                                {{ event.child }} · {{ event.status }} <time :datetime="event.recorded_at">{{ eventTime(event.recorded_at) }}</time>
                            </li>
                        </ul>
                    </details>
                </div>
                <section v-if="child && scheduleEditor === 'date'" id="desk-date-panel"
                    class="desk-registration-panel" aria-label="날짜별 일정 관리">
                    <form class="desk-form" @submit.prevent="addDay">
                        <div class="desk-registration-heading">
                            <h3>{{ editingDate !== null ? '날짜별 일정 수정' : '특정 날짜 할 일 등록' }}</h3>
                            <button type="button" class="desk-panel-close" :disabled="busy" @click="closeScheduleEditor">닫기</button>
                        </div>
                        <label>날짜<input ref="registrationDay" v-model="registrationDay" type="date" required></label>
                        <label>할 일<input ref="dayTitle" v-model="dayTitle" maxlength="100" required placeholder="예: 코딩 수업"></label>
                        <label class="desk-reward-permission">
                            <input type="checkbox" v-model="dateRewardAllowed" :disabled="busy">
                            숙제방·미래투자 보상 요청 허용
                        </label>
                        <button type="submit" class="desk-primary" :disabled="busy || !registrationDay || !dayTitle.trim()">
                            {{ editingDate !== null ? '수정 저장' : '이날 할 일 저장' }}
                        </button>
                        <button v-if="editingDate !== null" type="button" :disabled="busy" @click="resetDate">수정 취소</button>
                    </form>
                    <ul v-if="dayGroups[1].tasks.length" class="desk-task-list desk-saved-rules" :aria-label="dayLabel + '의 날짜별 일정'">
                        <li v-for="task in dayGroups[1].tasks" :key="task.id">
                            <span>{{ task.title }}</span>
                            <button type="button" class="desk-reward-button" :aria-label="task.title + ' 날짜별 일정 수정'"
                                :disabled="busy" @click="editDate(task)">수정</button>
                            <button type="button" class="desk-remove" :aria-label="task.title + ' 날짜별 일정 삭제'"
                                :disabled="busy" @click="remove(task)">삭제</button>
                        </li>
                    </ul>
                </section>
                <section v-if="child && scheduleEditor === 'weekly'" id="desk-weekly-panel"
                    class="desk-registration-panel desk-repeat-list" aria-label="정기 일정 관리">
                    <form class="desk-form" @submit.prevent="saveWeekly">
                        <div class="desk-registration-heading">
                            <h3>{{ editingRule !== null ? '정기 일정 수정' : '정기 일정 등록' }}</h3>
                            <button type="button" class="desk-panel-close" :disabled="busy" @click="closeScheduleEditor">닫기</button>
                        </div>
                        <label>할 일<input ref="weeklyTitle" v-model="weeklyTitle" maxlength="100" required placeholder="예: 독서"></label>
                        <fieldset :disabled="busy">
                            <legend>반복할 요일 · 여러 개 선택</legend>
                            <div class="desk-repeat-days">
                                <label v-for="(weekday, index) in weekdays" :key="weekday">
                                    <input type="checkbox" v-model="selectedWeekdays" :value="index">
                                    <span>{{ weekday }}</span>
                                </label>
                            </div>
                        </fieldset>
                        <label class="desk-reward-permission">
                            <input type="checkbox" v-model="weeklyRewardAllowed" :disabled="busy">
                            숙제방·미래투자 보상 요청 허용
                        </label>
                        <button type="submit" class="desk-primary"
                            :disabled="busy || !weeklyTitle.trim() || !selectedWeekdays.length">
                            {{ editingRule !== null ? '수정 저장' : '정기 일정 저장' }}
                        </button>
                        <button v-if="editingRule !== null" type="button" :disabled="busy" @click="resetWeekly">수정 취소</button>
                    </form>
                    <ul v-if="rules.length" class="desk-task-list desk-saved-rules" aria-label="등록된 정기 일정">
                        <li v-for="rule in rules" :key="rule.id">
                            <span>{{ rule.title }} <small>매주 {{ rule.weekdays.map(day => weekdays[day]).join(' · ') }}</small></span>
                            <button type="button" class="desk-reward-button" :aria-label="rule.title + ' 정기 일정 수정'"
                                :disabled="busy" @click="editWeekly(rule)">수정</button>
                            <button type="button" class="desk-remove" :aria-label="rule.title + ' 정기 일정 삭제'" :disabled="busy" @click="remove(rule)">삭제</button>
                        </li>
                    </ul>
                </section>
                <div class="desk-planner">
                    <section class="desk-calendar" aria-label="월간 달력">
                        <div class="desk-month">
                            <button type="button" aria-label="지난달" :disabled="busy" @click="shiftMonth(-1)">‹</button>
                            <h3>{{ monthLabel }}</h3>
                            <button type="button" aria-label="다음 달" :disabled="busy" @click="shiftMonth(1)">›</button>
                        </div>
                        <div class="desk-month-grid">
                            <span v-for="weekday in weekdays" :key="weekday" class="desk-weekday">{{ weekday }}</span>
                            <template v-for="cell in cells" :key="cell.key">
                                <span v-if="!cell.day" aria-hidden="true"></span>
                                <button v-else type="button" :aria-pressed="selectedDay === cell.key" :aria-current="today === cell.key ? 'date' : null"
                                    :aria-label="cell.key + (cell.tasks.length ? ' 일정 ' + cell.tasks.length + '건' : '')"
                                    :disabled="busy" @click="selectDay(cell.key)">
                                    <span>{{ cell.day }}</span>
                                    <span v-for="task in cell.tasks.slice(0, 2)" :key="task.id" class="desk-calendar-task" :class="{done: task.done}">{{ task.title }}</span>
                                    <small v-if="cell.tasks.length > 2">+{{ cell.tasks.length - 2 }}</small>
                                </button>
                            </template>
                        </div>
                        <button v-if="adminToken" type="button" class="desk-today" :disabled="busy" @click="selectDay(today)">오늘로 돌아가기</button>
                    </section>
                    <section class="desk-day">
                        <h3>{{ selectedDay === today ? '오늘 할 일' : '이날의 일정' }} <small>{{ dayLabel }}</small></h3>
                        <p v-if="!child" class="desk-hint">일정을 볼 아이를 골라 주세요.</p>
                        <p v-else-if="loading && !dayTasks.length" class="desk-hint">일정을 불러오는 중이에요.</p>
                        <p v-else-if="selectedDay === today && dayTasks.length" class="desk-hint">할 일을 마쳤다면 오른쪽에서 보상을 요청할 수 있어요.</p>
                        <section v-for="group in dayGroups" :key="group.key" class="desk-day-group">
                        <div class="desk-day-group-heading" :class="'desk-day-group-' + group.key">
                            <h4>{{ group.label }}</h4>
                        </div>
                        <p v-if="child && !loading && !group.tasks.length" class="desk-group-empty">등록된 할 일이 없어요.</p>
                        <desk-task-list v-if="group.tasks.length" :key="child + group.key + selectedDay" :tasks="group.tasks"
                            :actionable="selectedDay === today" :busy="busy" @check="check" @reward="requestReward"></desk-task-list>
                        </section>
                    </section>
                </div>
                </template>
                </div>
                <div v-if="!adminToken" class="desk-navigation-footer">
                    <button v-if="showCalendar" type="button" class="desk-today" :disabled="busy" @click="selectDay(today)">오늘로 돌아가기</button>
                    <button v-else type="button" class="desk-switch" @click="$emit('open-island')">숙제방·미래투자 로그인으로 ↓</button>
                </div>
            </section>`
    };
})();
