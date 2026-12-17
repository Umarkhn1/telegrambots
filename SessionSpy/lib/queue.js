import { QueueClient } from '@vercel/queue';

// Сообщения привязаны к деплою, который их отправил; старую цепочку
// после нового деплоя останавливает isCurrentDeployment()
export const queue = new QueueClient({ region: 'iad1' });

const MINUTE = 60_000;

// Один тик на минуту: ключ идемпотентности склеивает параллельные цепочки
export function scheduleNextTick() {
  const now = Date.now();
  const slot = Math.floor(now / MINUTE) + 1;
  return queue.send('tick', {}, {
    delaySeconds: Math.max(1, Math.ceil((slot * MINUTE - now) / 1000)),
    idempotencyKey: `tick-${slot}`,
  });
}

export async function isCurrentDeployment() {
  try {
    const r = await fetch(`https://${process.env.VERCEL_PROJECT_PRODUCTION_URL}/api/version`, {
      signal: AbortSignal.timeout(10_000),
    });
    if (!r.ok) return true;
    return (await r.text()) === process.env.VERCEL_DEPLOYMENT_ID;
  } catch {
    return true; // не уверены — продолжаем проверять
  }
}
