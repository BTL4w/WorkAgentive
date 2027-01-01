// Run from frontend with the January demo and a project manager account.
const { chromium } = require(process.cwd() + '/node_modules/@playwright/test');
const { readFileSync } = require('node:fs');
const prompt = readFileSync(__dirname + '/../t55/README.md', 'utf8')
  .split('\n').find(line => line.startsWith('3. Hãy')).slice(3);

async function trial(browser) {
  const page = await browser.newPage({ baseURL: 'http://localhost:3000', locale: 'vi-VN' });
  try {
    await page.goto('/login');
    await page.getByLabel('Email').fill(process.env.DEMO_EMAIL);
    await page.locator('input[type=password]').fill(process.env.DEMO_PASSWORD);
    await page.locator('input[type=password]').press('Enter');
    await page.waitForURL(u => u.pathname !== '/login');
    await page.goto('/?view=assistant');
    await page.getByLabel('Nhắn cho Trợ lý AI').fill(prompt);
    await page.getByRole('button', { name: 'Gửi', exact: true }).click();
    await page.waitForURL(u => u.searchParams.has('conversation'));
    const id = new URL(page.url()).searchParams.get('conversation');
    for (let i = 0; i < 85; i++) {
      await page.waitForTimeout(2000);
      const res = await page.request.get('/api/v1/ai/conversations/' + id + '?include_reassignments=true');
      if (!res.ok()) continue;
      const answer = (await res.json()).messages.find(m => m.role === 'ASSISTANT');
      if (!answer) continue;
      await page.waitForTimeout(1600);
      const preview = answer.split_preview;
      const rendered = await page.locator('.week-move-card li').count();
      const pass = !answer.reassignment && rendered === 3 &&
        preview?.task === 'Đối soát dữ liệu ba miền' &&
        preview.parts.map(p => p.hours).sort().join() === '4,4,6' &&
        preview.loads.length === 2 && preview.loads.every(l => l.after <= l.capacity);
      return { id, rendered, card: !!answer.reassignment, pass: !!pass };
    }
    return { id, pass: false, timeout: true };
  } finally {
    await page.close();
  }
}

(async () => {
  const browser = await chromium.launch();
  try {
    for (let i = 0; i < 3; i++) {
      const start = Date.now();
      const result = await trial(browser);
      console.log(JSON.stringify({ ...result, ms: Date.now() - start }));
      if (!result.pass) process.exitCode = 1;
      if (result.card) break;
    }
  } finally {
    await browser.close();
  }
})();
