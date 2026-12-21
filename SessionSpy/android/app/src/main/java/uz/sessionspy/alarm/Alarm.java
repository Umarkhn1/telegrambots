package uz.sessionspy.alarm;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.os.VibratorManager;

import org.json.JSONObject;

/**
 * Громкий будильник: звук через канал будильника (звонит и в беззвучном
 * режиме), громкость на максимум, вибрация и экран поверх блокировки.
 */
final class Alarm {
    static final String CH_ALARM = "alarm";
    static final String CH_SERVICE = "service";
    static final String CH_INFO = "info";
    static final String CH_QUIET = "alarm_quiet";
    static final int NOTIF_ALARM = 2;
    static final int NOTIF_INFO = 3;
    private static final long MAX_RING_MS = 10 * 60_000L;

    private static MediaPlayer player;
    private static int savedVolume = -1;
    private static final Handler main = new Handler(Looper.getMainLooper());
    private static Context app;
    private static final Runnable autoStop = () -> {
        if (Alarm.app != null) stop(Alarm.app, false);
    };

    static void channels(Context ctx) {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        NotificationChannel alarm = new NotificationChannel(CH_ALARM, "Будильник брони",
                NotificationManager.IMPORTANCE_HIGH);
        alarm.setDescription("Бронь поставлена или появились сеансы — пора оплачивать");
        alarm.setSound(null, null);          // звук играет само приложение, по кругу
        alarm.enableVibration(false);        // и вибрирует тоже само
        alarm.setBypassDnd(true);
        alarm.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
        nm.createNotificationChannel(alarm);

        NotificationChannel svc = new NotificationChannel(CH_SERVICE, "Связь с ботом",
                NotificationManager.IMPORTANCE_LOW);
        svc.setDescription("Постоянное уведомление: приложение на связи с ботом");
        svc.setShowBadge(false);
        nm.createNotificationChannel(svc);

        NotificationChannel quiet = new NotificationChannel(CH_QUIET, "Будильник идёт",
                NotificationManager.IMPORTANCE_LOW);
        quiet.setDescription("Будильник звонит, а его экран свёрнут");
        quiet.setSound(null, null);
        nm.createNotificationChannel(quiet);

        NotificationChannel info = new NotificationChannel(CH_INFO, "Новые сеансы (тихо)",
                NotificationManager.IMPORTANCE_DEFAULT);
        nm.createNotificationChannel(info);
    }

    static boolean ringing() {
        return player != null;
    }

    /** Звонить по событию бота. Повторный вызов просто меняет показанное событие. */
    static synchronized void ring(Context ctx, JSONObject ev) {
        app = ctx.getApplicationContext();
        new Prefs(app).current(ev);
        channels(app);
        startSound(app);
        startVibration(app);
        showNotification(app, ev);

        long until = ev.optLong("until", 0) * 1000L;
        long ms = MAX_RING_MS;
        if (until > 0) ms = Math.max(30_000L, Math.min(ms, until - System.currentTimeMillis()));
        main.removeCallbacks(autoStop);
        main.postDelayed(autoStop, ms);

        // Экран приложения поверх всего. С заблокированным экраном его
        // открывает полноэкранное уведомление, с открытым — пробуем сами.
        try {
            app.startActivity(new Intent(app, AlarmActivity.class)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_USER_ACTION));
        } catch (Exception ignored) {
        }
    }

    /** Выключить звук. ack — пользователь видел: продления этой брони не будят. */
    static synchronized void stop(Context ctx, boolean ack) {
        app = ctx.getApplicationContext();
        main.removeCallbacks(autoStop);
        if (player != null) {
            try {
                player.stop();
            } catch (Exception ignored) {
            }
            player.release();
            player = null;
        }
        AudioManager am = app.getSystemService(AudioManager.class);
        if (savedVolume >= 0) {
            try {
                am.setStreamVolume(AudioManager.STREAM_ALARM, savedVolume, 0);
            } catch (Exception ignored) {
            }
            savedVolume = -1;
        }
        vibrator(app).cancel();
        app.getSystemService(NotificationManager.class).cancel(NOTIF_ALARM);
        Prefs prefs = new Prefs(app);
        JSONObject cur = prefs.current();
        if (ack && cur != null) prefs.ack(cur.optString("sub"), true);
    }

    /** Совсем убрать событие: бронь оплачена или снята. */
    static synchronized void clear(Context ctx) {
        stop(ctx, false);
        new Prefs(ctx).current(null);
    }

    private static void startSound(Context ctx) {
        if (player != null) return;
        AudioManager am = ctx.getSystemService(AudioManager.class);
        try {
            if (savedVolume < 0) savedVolume = am.getStreamVolume(AudioManager.STREAM_ALARM);
            am.setStreamVolume(AudioManager.STREAM_ALARM, am.getStreamMaxVolume(AudioManager.STREAM_ALARM), 0);
        } catch (Exception ignored) {
        }
        // своя мелодия, если выбрана; не открылась — обычный звук будильника
        if (Media.has(ctx, Media.SOUND) && play(ctx, Uri.fromFile(Media.file(ctx, Media.SOUND)))) return;
        Uri uri = RingtoneManager.getActualDefaultRingtoneUri(ctx, RingtoneManager.TYPE_ALARM);
        if (uri == null) uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE);
        if (uri == null) uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION);
        play(ctx, uri);
    }

    private static boolean play(Context ctx, Uri uri) {
        try {
            MediaPlayer mp = new MediaPlayer();
            mp.setAudioAttributes(new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build());
            mp.setDataSource(ctx, uri);
            mp.setLooping(true);
            mp.prepare();
            mp.start();
            player = mp;
            return true;
        } catch (Exception e) {
            player = null;
            return false;
        }
    }

    private static Vibrator vibrator(Context ctx) {
        if (Build.VERSION.SDK_INT >= 31) {
            return ctx.getSystemService(VibratorManager.class).getDefaultVibrator();
        }
        return ctx.getSystemService(Vibrator.class);
    }

    /** Вибрация на полную силу: длинные удары по секунде с короткими паузами. */
    private static void startVibration(Context ctx) {
        long[] timings = {0, 1200, 200, 1200, 200, 500, 120, 500, 120, 500, 300};
        int[] amps = {0, 255, 0, 255, 0, 255, 0, 255, 0, 255, 0};
        Vibrator v = vibrator(ctx);
        VibrationEffect effect = v.hasAmplitudeControl()
                ? VibrationEffect.createWaveform(timings, amps, 1)
                : VibrationEffect.createWaveform(timings, 1);
        if (Build.VERSION.SDK_INT >= 33) {
            v.vibrate(effect, new android.os.VibrationAttributes.Builder()
                    .setUsage(android.os.VibrationAttributes.USAGE_ALARM).build());
        } else {
            v.vibrate(effect, new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM).build());
        }
    }

    static String headline(JSONObject ev) {
        switch (ev.optString("kind")) {
            case "booked": return "🎟 Бронь! Оплатите";
            case "sessions": return "🎬 Появились сеансы";
            default: return "⏰ Проверка будильника";
        }
    }

    /** Экран будильника открыт — всплывающая плашка над ним только мешает. */
    static void hideBanner(Context ctx) {
        ctx.getSystemService(NotificationManager.class).cancel(NOTIF_ALARM);
    }

    /** Экран свернули, а звонок идёт — тихая плашка, чтобы вернуться к нему. */
    static void quietBanner(Context ctx) {
        JSONObject ev = new Prefs(ctx).current();
        if (ev == null || !ringing()) return;
        PendingIntent open = PendingIntent.getActivity(ctx, 1,
                new Intent(ctx, AlarmActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        PendingIntent stop = PendingIntent.getBroadcast(ctx, 2,
                new Intent(ctx, BootReceiver.class).setAction(BootReceiver.ACTION_STOP),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification n = new Notification.Builder(ctx, CH_QUIET)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle(headline(ev))
                .setContentText(ev.optString("title"))
                .setContentIntent(open)
                .setOngoing(true)
                .addAction(new Notification.Action.Builder(null, "🔕 Стоп", stop).build())
                .build();
        ctx.getSystemService(NotificationManager.class).notify(NOTIF_ALARM, n);
    }

    private static void showNotification(Context ctx, JSONObject ev) {
        PendingIntent full = PendingIntent.getActivity(ctx, 1,
                new Intent(ctx, AlarmActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        PendingIntent stop = PendingIntent.getBroadcast(ctx, 2,
                new Intent(ctx, BootReceiver.class).setAction(BootReceiver.ACTION_STOP),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        String body = ev.optString("title") + "\n" + ev.optString("when") +
                (ev.optString("seats").isEmpty() ? "" : "\n" + ev.optString("seats"));
        Notification n = new Notification.Builder(ctx, CH_ALARM)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle(headline(ev))
                .setContentText(ev.optString("title"))
                .setStyle(new Notification.BigTextStyle().bigText(body))
                .setCategory(Notification.CATEGORY_ALARM)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setFullScreenIntent(full, true)
                .setContentIntent(full)
                .setOngoing(true)
                .addAction(new Notification.Action.Builder(null, "🔕 Стоп", stop).build())
                .build();
        n.flags |= Notification.FLAG_INSISTENT;
        ctx.getSystemService(NotificationManager.class).notify(NOTIF_ALARM, n);
    }

    /** Тихое уведомление о сеансах, если звонить на них выключено. */
    static void quiet(Context ctx, JSONObject ev) {
        channels(ctx);
        PendingIntent open = PendingIntent.getActivity(ctx, 3, new Intent(ctx, MainActivity.class),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification n = new Notification.Builder(ctx, CH_INFO)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle(headline(ev) + " · " + ev.optString("title"))
                .setStyle(new Notification.BigTextStyle().bigText(ev.optString("when")))
                .setContentText(ev.optString("when"))
                .setContentIntent(open)
                .setAutoCancel(true)
                .build();
        ctx.getSystemService(NotificationManager.class).notify(NOTIF_INFO, n);
    }
}
