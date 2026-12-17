export const GET = () =>
  new Response(process.env.VERCEL_DEPLOYMENT_ID, { headers: { 'cache-control': 'no-store' } });
