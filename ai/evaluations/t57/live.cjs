// Run from frontend against an isolated January demo. This runner never approves.
const { chromium } = require(process.cwd() + '/node_modules/@playwright/test');
const assert = require('node:assert/strict');
const cases = {
  tasks: 'Liệt kê công việc của dự án Hải Đăng Logistics, trình bày bảng hạn hoàn thành trước trạng thái, sau đó biểu đồ thanh theo trạng thái.',
  plain: 'Liệt kê công việc của dự án Hải Đăng Logistics kèm hạn và trạng thái.',
  ambiguous: 'Cho tôi xem bảng công việc của dự án đó.',
  review: 'Hãy chuẩn bị phương án cân bằng tải tuần 4 dự án Hải Đăng Logistics bằng đổi người trong tuần để tôi duyệt, giữ nguyên hạn. Chưa áp dụng.',
  team: 'Hãy cân bằng tải tuần 4 cho toàn đội Hải Đăng Logistics bằng cách đổi người nguyên việc trong tuần, giữ deadline. So sánh tối đa 3 phương án. Nêu giờ trước, sau và giờ dự phòng. Chỉ mô phỏng, không tạo thẻ.',
  select: 'Chọn phương án 2 trong bảng cân bằng tải tuần 4 của Hải Đăng Logistics ở trên, chuẩn bị để tôi duyệt.',
  split: 'Dự án Hải Đăng Logistics tuần 5, hãy chia công việc “Đối soát dữ liệu ba miền” thành đúng 3 việc thành phần theo từng miền và phân bổ lại cho đội để hết quá tải. Giữ nguyên hạn và tổng giờ. Chỉ mô phỏng, không tạo thẻ.',
  deadline: 'Mô phỏng một phương án duy nhất cân bằng tải tuần 4 cho đội Hải Đăng Logistics. Bắt buộc kết hợp cả ba cách trong cùng phương án gồm đổi người nguyên việc, dời việc khác sang tuần 5 và chia một việc để phân bổ lại. Giữ nguyên deadline. Nếu không làm được thì nêu rõ vì sao. Không tạo thẻ.',
  combined: 'Dự án Hải Đăng Logistics tuần 4, mô phỏng một phương án duy nhất bắt buộc đồng thời đổi người nguyên việc, dời một việc khác sang tuần 5 và chia “Gộp tuyến trùng” thành hai phần theo miền để phân bổ lại. Giữ deadline. Cho biết tải trước và sau. Không tạo thẻ.',
  move: 'Chỉ mô phỏng dời nguyên việc từ tuần 4 sang tuần 5 cho cả đội Hải Đăng Logistics để giảm quá tải, giữ nguyên người phụ trách và deadline. Cho tôi xem phương án khả thi. Không tạo thẻ.',
};

// The same business task with a different presentation request. Never approve.
const layouts = {
  table: 'Trình bày tải theo từng người bằng bảng chỉ có hai cột số theo thứ tự giờ dự phòng sau điều chỉnh, rồi giờ sau điều chỉnh.',
  visual: 'Đầu tiên hiện các chỉ số tổng hợp, ngay sau đó là biểu đồ thanh tải từng người.',
  timeline: 'Hiện dòng thời gian theo tuần trước rồi đến biểu đồ thanh tải.',
  ranked: 'Hiển thị đề xuất ưu tiên trước, tiếp theo là bảng so sánh các phương án, cuối cùng là biểu đồ thanh tải.',
};
const style = process.env.TEST_LAYOUT;
if (style) assert(Object.hasOwn(layouts, style));

async function verifyLayout(name, last, panel, id) {
  const layout = name === 'move' ? last.schedule_layout : last.workload_layout;
  console.log(JSON.stringify({ id, style, layout: layout ?? null }));
  if (!style) return;
  assert(layout, 'Missing layout');
  const container = name === 'move' ? panel.locator('details[open]').first() : panel;
  const messages = require(process.cwd() + '/src/shared/i18n/messages/vi.json').assistant.teamComparison;
  const bars = container.getByRole('list', { name: messages.loads });
  if (style === 'table') {
    assert.equal(layout.group_by, 'member');
    assert.deepEqual(layout.columns, ['spare', 'after']);
    const table = container.getByRole('table', { name: messages.loads });
    await table.waitFor({ timeout: 5000 });
    assert.deepEqual(await table.getByRole('columnheader').allTextContents(),
      [messages.loads, messages.spareColumn, messages.after]);
    const loads = name === 'move' ? last.schedule_preview.trials[0].loads : last.workload_view.options[0].loads;
    for (const row of loads) {
      const cells = table.getByRole('row').filter({ hasText: row.member + ' · Tuần ' + row.week }).getByRole('cell');
      assert.deepEqual(await cells.allTextContents(), [(row.capacity - row.after) + ' h', row.after + ' h']);
    }
  } else {
    await bars.waitFor({ timeout: 5000 });
    if (style === 'visual') {
      assert.deepEqual(layout.blocks.slice(0, 2), ['metrics', 'bars']);
      assert(await container.getByText(messages.excessHours, { exact: true }).isVisible());
    } else if (style === 'timeline') {
      assert.deepEqual(layout.blocks.slice(0, 2), ['timeline', 'bars']);
      assert(await container.getByRole('list', { name: messages.timeline }).isVisible());
    } else {
      assert.deepEqual(layout.blocks.slice(0, 2), ['recommendation', 'comparison']);
      assert.equal(layout.blocks.at(-1), 'bars');
      const preferred = panel.getByText(messages.preferred + ' · ', { exact: false }).first();
      assert(await preferred.isVisible());
      const comparison = panel.getByRole('radiogroup', { name: messages.compare });
      assert(await comparison.isVisible());
      if (layout.blocks.includes('table')) {
        assert(await panel.getByRole('table', { name: messages.loads }).isVisible());
      }
      assert.equal(await panel.getByRole('radio').count(), 3);
      await panel.getByRole('radio').nth(1).check();
      assert(await panel.getByRole('radio').nth(1).isChecked());
    }
  }
}

function verify(name, last, review, rendered) {
  const answer = last.content_blocks.filter(b => b.kind === 'text').map(b => b.text).join('\n');
  assert(answer.trim());
  // Assert the deterministic Vietnamese publication fields separately from the panel.
  function verifyDeadline(due) {
    assert(answer.includes(due.split('-').reverse().join('/')));
    assert(answer.includes('kiểm tra lịch từng ngày'));
  }
  assert(!last.week_move && !last.reassignment);
  if (name !== 'select') assert(!review);
  assert(rendered, 'Missing workload panel');
  const view = last.workload_view;
  switch (name) {
    case 'team': {
      const team = last.team_comparison;
      assert.equal(team.week, 4);
      assert.equal(team.options.length, 3);
      for (const o of team.options) {
        assert.equal(o.overload_before, 24);
        assert.equal(o.overload_after, 0);
        assert.equal(o.changes.reduce((sum, c) => sum + c.hours, 0), 30);
        assert(o.changes.every(c => c.source_week === 4 && c.target_week === 4 &&
          c.source !== c.target && c.due === '2027-01-24'));
        assert.equal(o.loads.length, 2);
        assert(o.loads.every(l => l.capacity - l.after === 6));
      }
      break;
    }
    case 'select':
      assert.equal(review.status, 'PENDING');
      assert.equal(review.option, 2);
      assert.equal(review.plan.changes.length, 4);
      break;
    case 'split': {
      const split = last.split_preview;
      assert.equal(split.task, 'Đối soát dữ liệu ba miền');
      assert.deepEqual(split.parts.map(p => p.hours).sort(), [4, 4, 6]);
      assert.equal(split.due, '2027-01-29');
      assert.equal(split.loads.length, 2);
      assert(split.loads.every(l => l.after === l.capacity));
      for (const row of split.loads) {
        assert(answer.includes(`${row.member} (tuần ${split.week}, ${row.after}/${row.capacity} h)`));
      }
      break;
    }
    case 'deadline':
      assert.equal(view.kind, 'deadline');
      assert.equal(view.task_count, 8);
      assert.equal(view.latest_due, '2027-01-24');
      assert.equal(view.target_start, '2027-01-25');
      break;
    case 'combined': {
      assert.equal(view.kind, 'combined');
      const [plan] = view.options;
      assert.equal(plan.overload_before, 24);
      assert.equal(plan.overload_after, 0);
      assert(plan.changes.some(c => c.target_week === 5 && c.source === c.target && c.hours === 8));
      assert(plan.changes.some(c => c.target_week === 4 && c.source !== c.target));
      assert.equal(plan.splits[0].task, 'Gộp tuyến trùng');
      assert.deepEqual(plan.splits[0].parts.map(p => p.hours), [4, 4]);
      assert(plan.loads.every(l => l.after <= l.capacity));
      const transfers = plan.changes.filter(c => c.source_week === c.target_week);
      assert.equal(transfers.reduce((total, c) => total + c.hours, 0), 23);
      assert(answer.includes('23 h — '));
      for (const change of transfers) assert(answer.includes(`${change.task} (${change.hours} h)`));
      for (const change of plan.changes.filter(c => c.source_week !== c.target_week)) {
        assert.equal(change.target_end, '2027-01-31');
        if (process.env.TEST_DUE) assert.equal(change.due, process.env.TEST_DUE);
        if (change.due && change.due < change.target_end) verifyDeadline(change.due);
      }
      break;
    }
    case 'move': {
      const { trials } = last.schedule_preview;
      const trial = trials.find(t => t.tasks.length === 1 && t.tasks[0].title === 'Đồng bộ tồn kho');
      assert(trial, 'Expected a standalone inventory sync trial');
      const { check } = trial.tasks[0];
      assert.deepEqual(trial.loads.map(l => [l.week, l.before, l.after, l.capacity]).sort(),
        [[4, 64, 56, 40], [5, 28, 36, 40]]);
      assert(['2027-01-27', '2027-01-31'].includes(check.due));
      if (process.env.TEST_DUE) assert.equal(check.due, process.env.TEST_DUE);
      const clear = check.due === '2027-01-31';
      assert.equal(check.deadline, clear ? 'CLEAR' : 'WITHIN_WEEK');
      assert.equal(trial.review_week, clear ? 5 : null);
      if (!clear) verifyDeadline(check.due);
      break;
    }
  }
}

async function send(page, name, parent) {
  if (!parent) await page.goto('/?view=assistant');
  const start = Date.now();
  await page.getByLabel('Nhắn cho Trợ lý AI').fill(cases[name] + (style ? ' ' + layouts[style] : ''));
  await page.getByRole('button', { name: 'Gửi', exact: true }).click();
  await page.waitForURL(u => u.searchParams.has('conversation'));
  const id = new URL(page.url()).searchParams.get('conversation');
  if (parent) assert.equal(id, parent);
  await checkSnapshot(page, name, id, start);
  return id;
}

const uiCases = ['tasks', 'plain', 'ambiguous', 'review'];

async function verifyTasks(page, response, last, id, name, ms) {
  const view = last.task_view;
  const review = !!(last.workload_review || last.reassignment || last.week_move);
  const kinds = last.content_blocks.map(block => block.kind);
  console.log(JSON.stringify({ id, name, ms, kinds, rows: view?.rows.length ?? 0, review }));
  assert.equal(response.headers()['cache-control'], 'private, no-store');
  assert.equal(review, name === 'review');
  if (name === 'ambiguous' || name === 'review' || process.env.TEST_TASK_BASELINE === '1') {
    assert(!view);
    assert(!kinds.includes('safe_error'));
    return;
  }
  if (name === 'plain' && !view) {
    assert(kinds.includes('text'));
    return;
  }
  assert(view, 'Missing task view');
  const evidence = last.content_blocks.filter(b => b.kind === 'work_evidence');
  assert.equal(evidence.length, 1);
  assert.equal(view.scope, 'displayed_rows');
  assert.deepEqual(view.rows.map(r => [r.evidence_id, r.version]),
    evidence[0].evidence.map(r => [r.evidence_id, r.version]));
  const table = page.getByRole('table', { name: 'Công việc', exact: true });
  await table.waitFor({ timeout: 10000 });
  const titles = await table.getByRole('rowheader').allTextContents();
  assert.deepEqual(titles, view.rows.map(r => r.title));
  if (name === 'tasks') {
    assert.deepEqual(view.layout.blocks, ['table', 'bars']);
    assert.deepEqual(await table.getByRole('columnheader').allTextContents(),
      ['Công việc', 'Hạn hoàn thành', 'Trạng thái']);
    const bars = page.getByRole('list', { name: 'Công việc', exact: true });
    const labels = require(process.cwd() + '/src/shared/i18n/messages/vi.json').assistant.taskView;
    for (const status of new Set(view.rows.map(r => r.status))) {
      const count = view.rows.filter(r => r.status === status).length;
      const row = bars.getByRole('listitem').filter({ hasText: labels[status] });
      assert(await row.getByText(String(count), { exact: true }).isVisible());
    }
  }
}

async function checkSnapshot(page, name, id, start, replay = false) {
  const endpoint = '/api/v1/ai/conversations/' + id + '?include_reassignments=true&include_week_moves=true';
  while (Date.now() - start < 180000) {
    await page.waitForTimeout(1200);
    const url = new URL(endpoint, page.url());
    if (process.env.TEST_API_PORT) url.port = process.env.TEST_API_PORT;
    if (uiCases.includes(name)) url.searchParams.set('include_task_view', 'true');
    const response = await page.request.get(url.href);
    assert(response.ok(), 'Snapshot HTTP ' + response.status());
    const { messages } = await response.json();
    const last = messages.at(-1);
    if (messages.length < (name === 'select' ? 4 : 2) || last.role !== 'ASSISTANT' ||
        !last.content_blocks.some(b => b.kind !== 'activity')) continue;
    const ms = Date.now() - start;
    if (uiCases.includes(name)) {
      await verifyTasks(page, response, last, id, name, ms);
      const legacy = await page.request.get(url.origin + url.pathname);
      assert(legacy.ok() && !(await legacy.json()).messages.some(m => m.task_view));
      return;
    }
    const review = messages.find(m => m.workload_review)?.workload_review;
    const projection = {
      team: last.team_comparison,
      select: review,
      split: last.split_preview,
      deadline: last.workload_view,
      combined: last.workload_view,
      move: last.schedule_preview,
    }[name];
    const kinds = last.content_blocks.map(b => b.kind).join(',');
    assert(projection, `${name} ${id}: missing snapshot data (blocks=${kinds}), check metrics.sql`);

    const panel = page.locator('section[aria-label^="Mô phỏng"],section[aria-label^="Duyệt phương án"],section[aria-label^="Không thể giữ"]').last();
    await panel.waitFor({ timeout: 10000 }).catch(() => {
      throw new Error(`${name} ${id}: snapshot data present but panel not visible within 10s`);
    });
    const rendered = await panel.isVisible();
    verify(name, last, review, rendered);
    if (style) {
      await verifyLayout(name, last, panel, id);
      if (replay) {
        await page.setViewportSize({ width: 390, height: 844 });
        await panel.scrollIntoViewIfNeeded();
        const box = await panel.boundingBox();
        assert(box && box.x >= 0 && box.x + box.width <= 391, 'Panel exceeds mobile viewport');
        await page.setViewportSize({ width: 1280, height: 720 });
      }
    }
    if (name === 'combined') {
      const { verifyDay } = require(process.cwd() + '/src/shared/i18n/messages/vi.json').assistant.teamComparison;
      const warning = panel.getByText(verifyDay, { exact: true });
      const group = panel.locator('details').filter({ has: page.getByText(verifyDay, { exact: true }) });
      const needsCheck = projection.options[0].changes.some(c =>
        c.source_week !== c.target_week && c.due && c.due < c.target_end);
      if (!needsCheck) {
        assert.equal(await warning.count(), 0);
        assert(!last.content_blocks.some(b => b.kind === 'text' && b.text.includes('kiểm tra lịch từng ngày')));
      } else {
        if (!await warning.isVisible()) await group.locator('summary').click({ timeout: 5000 });
        assert(await warning.isVisible(), 'Missing daily schedule warning');
      }
    }
    if (name === 'select') {
      assert.deepEqual(review.plan.changes, messages.find(m => m.team_comparison).team_comparison.options[1].changes);
      await page.getByRole('button', { name: 'Duyệt toàn bộ', exact: true }).waitFor();
    }
    if (name === 'split') assert.equal(await panel.locator('ol.team-balance-changes > li').count(), 3);
    console.log(JSON.stringify({ name, id, replay, start, ms, rendered,
      view: last.workload_view?.kind, options: last.team_comparison?.options.length,
      parts: last.split_preview?.parts.map(p => p.hours), selected: review?.option, status: review?.status,
      legacy: !!(last.week_move || last.reassignment) }));
    return;
  }
  throw new Error('Timed out ' + id);
}
(async () => {
  assert(process.argv.length > 2, 'Specify a T57 or task view case');
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ baseURL: 'http://localhost:3000', locale: 'vi-VN' });
    if (process.env.TEST_API_PORT) {
      const port = Number(process.env.TEST_API_PORT);
      assert(Number.isInteger(port) && port > 0 && port <= 65535);
      await page.route('**/api/v1/**', route => {
        const url = new URL(route.request().url());
        url.port = String(port);
        return route.continue({ url: url.href });
      });
    }
    await page.goto('/login');
    await page.getByLabel('Email').fill(process.env.DEMO_EMAIL);
    await page.locator('input[type=password]').fill(process.env.DEMO_PASSWORD);
    await page.locator('input[type=password]').press('Enter');
    await page.waitForURL(u => u.pathname !== '/login', { timeout: 60000 });
    if (process.argv[2] === '--replay') {
      const [, , , name, ...ids] = process.argv;
      assert(['move', 'combined', 'team', ...uiCases].includes(name) && ids.length, 'Specify a replay case and conversation IDs');
      for (const id of ids) {
        assert(/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id));
        await page.goto('/?view=assistant&conversation=' + id);
        try {
          await checkSnapshot(page, name, id, Date.now(), true);
        } catch (error) {
          if (error.message.includes(id)) throw error;
          throw new Error(`${name} ${id}: ${error.message}`);
        }
      }
      return;
    }
    for (const name of process.argv.slice(2)) {
      assert(Object.hasOwn(cases, name) && name !== 'select');
      const id = await send(page, name);
      if (name === 'team' && !style) await send(page, 'select', id);
    }
  } finally { await browser.close(); }
})().catch(e => { console.error(e.message.split('\n')[0]); process.exitCode = 1; });
