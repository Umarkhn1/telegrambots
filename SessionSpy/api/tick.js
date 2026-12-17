import { queue, scheduleNextTick, isCurrentDeployment } from '../lib/queue.js';

async function runWork() {
  const r = await fetch(`https://${process.env.VERCEL_PROJECT_PRODUCTION_URL}/api/work`, {
    method: 'POST',
    headers: { authorization: `Bearer ${process.env.WORK_SECRET}` },
    signal: AbortSignal.timeout(170_000),
  });
  console.log('work', r.status, await r.text());
}

export const POST = queue.handleCallback(async () => {
  if (!(await isCurrentDeployment())) {
    // Передаём цепочку новому деплою, чтобы не ждать сторожа
    const r = await fetch(`https://${process.env.VERCEL_PROJECT_PRODUCTION_URL}/api/kick`, {
      method: 'POST',
      headers: { authorization: `Bearer ${process.env.WORK_SECRET}` },
      signal: AbortSignal.timeout(20_000),
    }).catch((e) => ({ status: String(e) }));
    return console.log('устаревший деплой, цепочка передана новому:', r.status);
  }
  try {
    await runWork();
  } catch (e) {
    console.error('work failed', e);
  }
  await scheduleNextTick();
}, { retry: () => ({ afterSeconds: 10 }) });
