import { timingSafeEqual } from 'node:crypto';
import { scheduleNextTick } from '../lib/queue.js';

// Новый деплой принимает минутную цепочку от старого
export async function POST(request) {
  const want = Buffer.from(`Bearer ${process.env.WORK_SECRET || ''}`);
  const got = Buffer.from(request.headers.get('authorization') || '');
  if (!process.env.WORK_SECRET || got.length !== want.length || !timingSafeEqual(got, want)) {
    return new Response('forbidden', { status: 403 });
  }
  await scheduleNextTick();
  return new Response('ok');
}
