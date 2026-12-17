import { handleSchedule } from '@vercel/schedules';
import { scheduleNextTick } from '../lib/queue.js';

// Запускает ежеминутную цепочку и поднимает её, если она оборвалась
export const POST = handleSchedule(async () => {
  await scheduleNextTick();
});
