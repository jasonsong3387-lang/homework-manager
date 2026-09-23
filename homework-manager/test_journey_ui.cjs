// Pure view-model checks; never reads or writes the family's data.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(`${__dirname}/te_.py`, 'utf8');
const script = source.match(/<script>\s*(const \{ createApp \}[\s\S]*?)<\/script>/)[1];
let options;
vm.runInNewContext(script, { Vue: { createApp(config) { options = config; return { mount() {} }; } }, Date, Intl, setTimeout, clearTimeout });
const state = options.data();
for (const [name, method] of Object.entries(options.methods)) state[name] = method.bind(state);
for (const [name, getter] of Object.entries(options.computed)) Object.defineProperty(state, name, { get: getter.bind(state) });
const epoch = date => Date.parse(date) / 1000;
state.selectedChild = 'test';
state.journalNow = Date.parse('2026-09-23T10:00:00+09:00');
const logs = [
    { timestamp: epoch('2026-09-17T00:00:00+09:00'), name: 'week-start' },
    { timestamp: epoch('2026-09-16T23:59:59+09:00'), name: 'one-second-older' },
    { timestamp: epoch('2026-09-23T08:00:00+09:00'), name: 'today' },
    { time: '2026-08-01 12:30:00', name: 'legacy' },
    { name: 'no-date' },
    { timestamp: epoch('2025-12-31T23:59:00+09:00'), name: 'last-year' }
];
state.childrenData = { test: { used_rewards_today: logs, subjects_a: { school: [
    { title: 'approved', completed: true, approved: true },
    { title: 'waiting', completed: true, approved: false },
    { title: 'approved-two', completed: true, approved: true },
    { title: 'new', completed: false, approved: false }
] }, subjects_b: { garden: [{ title: 'investment', approved: true }] } } };
assert.equal(state.journalGroups.length, 1);
assert.equal(state.journalGroups[0].logs.map(x => x.name).join(','), 'today,week-start');
assert.equal(state.olderJournalCount, 4);
assert.equal(state.boardSubjects.school.map(x => x.sourceIndex).join(','), '1,3');
assert.equal(state.allPendingHomeworkTasks[0].index, 1);
state.currentGoalType = 'B';
assert.equal(state.boardSubjects.garden.length, 0);
state.showJournalArchive = true;
assert.equal(state.journalGroups.map(x => x.key).join(','), 'recent,2026-09,2026-08,2025-12,unknown');
assert.equal(state.journalGroups[2].logs.length, 0);
state.toggleJournalMonth('2026-08');
assert.equal(state.journalGroups[2].logs[0].name, 'legacy');
assert.equal(state.eventDate(null, '2026-08-01 12:30:00').toISOString(), '2026-08-01T03:30:00.000Z');
assert.equal(state.formatEventTime(null), '기록 없음');
assert.match(state.formatEventTime(epoch('2026-09-23T01:02:00Z')), /10:02/);
for (let i = 0; i < 43; i++) logs.push({ timestamp: epoch('2026-08-10T12:00:00+09:00') + i, name: `archive-${i}` });
assert.equal(state.journalGroups[2].total, 44);
assert.equal(state.journalGroups[2].logs.length, 20);
state.journalMonthLimits['2026-08'] += 20;
assert.equal(state.journalGroups[2].logs.length, 40);
state.journalMonthLimits['2026-08'] += 20;
assert.equal(state.journalGroups[2].logs.length, 44);
state.toggleJournalMonth('2026-08');
assert.equal(state.journalGroups[2].logs.length, 0);
assert.equal(state.formatRewardLogAmount({ minutes: 1000, unit: 'points' }), '+1000 포인트');
assert.equal(state.childrenData.test.subjects_a.school.length, 4);
assert.equal(logs.length, 49);
state.resetJournal();
assert.equal(state.showJournalArchive, false);
assert.equal(Object.keys(state.journalMonthLimits).length, 0);
console.log('Journey view-model checks passed: seven-day boundary, month grouping/paging, legacy dates, stable task indexes, units and reset.');
