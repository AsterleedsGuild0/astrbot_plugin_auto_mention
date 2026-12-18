import {test} from 'node:test';
import assert from 'node:assert/strict';
import {conflicts} from '../pages/manage/planner.js';

const settings = {gap:30, cooldown:300};
const make = (id, name, times, days=['周一']) => ({id, name, times, days, active:true});

test('前一天和上一周的时刻都会影响零点计划', () => {
  const t = make('a','开黑',['23:59','00:01'],['周日','周一','周二']);
  const warnings = conflicts([t],settings);
  assert.deepEqual(warnings,['周一 00:01:00 开黑：同任务冷却，预计跳过','周二 00:01:00 开黑：同任务冷却，预计跳过']);
});

test('同刻按任务 ID 排队，关闭的计划不参与', () => {
  const rows = [make('b','排位',['10:00']),make('a','开黑',['10:00']),make('c','副本',['10:00'])];
  assert.deepEqual(conflicts(rows,settings),['周一 10:00:00 开黑 → 周一 10:00:30 排位','周一 10:00:30 排位 → 周一 10:01:00 副本']);
  rows[0].active=false;
  assert.deepEqual(conflicts(rows,settings),['周一 10:00:00 开黑 → 周一 10:00:30 副本']);
});

test('冷却恰好结束不告警，调大后提示受影响计划', () => {
  const t=make('a','开黑',['20:00','20:05']);
  assert.deepEqual(conflicts([t],settings),[]);
  assert.deepEqual(conflicts([t],{...settings,cooldown:301}),['周一 20:05:00 开黑：同任务冷却，预计跳过']);
});
