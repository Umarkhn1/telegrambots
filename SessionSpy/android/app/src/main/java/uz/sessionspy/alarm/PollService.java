package uz.sessionspy.alarm;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * Постоянная связь с ботом: раз в 15 секунд забирает новые события.
 * Работает как служба переднего плана и держит процессор проснувшимся,
 * иначе в глубоком сне телефона будильник опоздал бы на минуты.
 */
public class PollService extends Service {
    static final long POLL_MS = 15_000L;
    private static final int NOTIF_SERVICE = 1;
    private static final int BEAT_EVERY = 8;   // отметка «на связи» раз в 2 минуты

    private volatile boolean running;
    private Thread worker;
    private PowerManager.WakeLock wake;

    static void start(Context ctx) {
        ctx.startForegroundService(new Intent(ctx, PollService.class));
    }

    static void stop(Context ctx) {
        ctx.stopService(new Intent(ctx, PollService.class));
    }

    @Override
    public void onCreate() {
        super.onCreate();
        Alarm.channels(this);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        Notification n = serviceNotification("Связь налаживается…");
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIF_SERVICE, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        } else {
            startForeground(NOTIF_SERVICE, n);
        }
        if (wake == null) {
            wake = getSystemService(PowerManager.class)
                    .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "sessionspy:poll");
            wake.setReferenceCounted(false);
            wake.acquire();
        }
        if (worker == null || !worker.isAlive()) {
            running = true;
            worker = new Thread(this::loop, "sessionspy-poll");
            worker.start();
        }
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        if (worker != null) worker.interrupt();
        if (wake != null && wake.isHeld()) wake.release();
        wake = null;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private void loop() {
        Prefs prefs = new Prefs(this);
        int n = 0;
        while (running) {
            if (!prefs.paired()) {
                prefs.status("Телефон не привязан", false);
                stopSelf();
                return;
            }
            try {
                JSONObject box = Api.sync(prefs.token(), prefs.seq(), n % BEAT_EVERY == 0);
                handle(prefs, box);
                String at = new SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(new Date());
                prefs.status("На связи", true);
                updateNotification("На связи · проверено в " + at);
            } catch (Api.Error e) {
                if (e.code == 403) {
                    prefs.unpair();
                    prefs.status("Бот не узнал телефон — привяжите заново через /phone", false);
                    updateNotification("Нужно привязать заново");
                    stopSelf();
                    return;
                }
                prefs.status(e.getMessage(), false);
                updateNotification("⚠️ " + e.getMessage());
            }
            n++;
            try {
                Thread.sleep(POLL_MS);
            } catch (InterruptedException e) {
                return;
            }
        }
    }

    private void handle(Prefs prefs, JSONObject box) {
        JSONArray holds = box.optJSONArray("holds");
        prefs.holds(holds == null ? new JSONArray() : holds);
        JSONArray events = box.optJSONArray("events");
        int seq = prefs.seq();
        if (events != null) {
            for (int i = 0; i < events.length(); i++) {
                JSONObject ev = events.optJSONObject(i);
                if (ev == null || ev.optInt("id") <= seq) continue;
                event(prefs, ev);
            }
        }
        prefs.seq(Math.max(seq, box.optInt("seq", seq)));

        // бронь пропала из списка (оплачена, снята, сгорела) — будильник о ней молчит
        JSONObject cur = prefs.current();
        if (cur != null && "booked".equals(cur.optString("kind")) && !hasHold(holds, cur.optString("sub"))) {
            Alarm.clear(this);
        }
    }

    private void event(Prefs prefs, JSONObject ev) {
        String kind = ev.optString("kind");
        String sub = ev.optString("sub");
        switch (kind) {
            case "booked":
                // продление брони, которую уже видели, не будит заново
                if (ev.optBoolean("renew") && prefs.acked().contains(sub)) {
                    JSONObject cur = prefs.current();
                    if (cur != null && sub.equals(cur.optString("sub"))) prefs.current(ev);
                    return;
                }
                Alarm.ring(this, ev);
                break;
            case "sessions":
                if (prefs.ringOnSessions()) Alarm.ring(this, ev); else Alarm.quiet(this, ev);
                break;
            case "test":
                Alarm.ring(this, ev);
                break;
            case "clear":
                prefs.ack(sub, false);
                JSONObject cur = prefs.current();
                if (cur != null && sub.equals(cur.optString("sub"))) Alarm.clear(this);
                break;
            default:
        }
    }

    private static boolean hasHold(JSONArray holds, String sub) {
        if (holds == null) return false;
        for (int i = 0; i < holds.length(); i++) {
            JSONObject h = holds.optJSONObject(i);
            if (h != null && sub.equals(h.optString("sub"))) return true;
        }
        return false;
    }

    private Notification serviceNotification(String text) {
        PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this, Alarm.CH_SERVICE)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle("SessionSpy")
                .setContentText(text)
                .setContentIntent(open)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .build();
    }

    private void updateNotification(String text) {
        getSystemService(NotificationManager.class).notify(NOTIF_SERVICE, serviceNotification(text));
    }
}
