package uz.sessionspy.alarm;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.KeyguardManager;
import android.content.Intent;
import android.net.Uri;
import android.widget.Toast;

/** Кнопки брони: оплатить, «я оплатил», снять бронь. Общие для двух экранов. */
final class Actions {
    static void pay(Activity a, String url) {
        Alarm.stop(a, true);
        Runnable open = () -> {
            try {
                a.startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
            } catch (Exception e) {
                Toast.makeText(a, "Не нашёл браузер", Toast.LENGTH_LONG).show();
            }
        };
        KeyguardManager km = a.getSystemService(KeyguardManager.class);
        if (km != null && km.isKeyguardLocked()) {
            km.requestDismissKeyguard(a, new KeyguardManager.KeyguardDismissCallback() {
                @Override
                public void onDismissSucceeded() {
                    open.run();
                }
            });
        } else {
            open.run();
        }
    }

    static void paid(Activity a, String sub, Runnable done) {
        call(a, "paid", sub, done);
    }

    static void release(Activity a, String sub, String seats, Runnable done) {
        new AlertDialog.Builder(a)
                .setTitle("Снять бронь?")
                .setMessage("Места " + seats + " освободятся на сайте, автобронь их больше не займёт.")
                .setPositiveButton("Снять", (d, w) -> call(a, "release", sub, done))
                .setNegativeButton("Отмена", null)
                .show();
    }

    private static void call(Activity a, String action, String sub, Runnable done) {
        Toast.makeText(a, "Отправляю боту…", Toast.LENGTH_SHORT).show();
        Prefs prefs = new Prefs(a);
        new Thread(() -> {
            String msg;
            boolean ok;
            try {
                msg = Api.act(prefs.token(), action, sub).optString("message", "готово");
                ok = true;
            } catch (Api.Error e) {
                msg = e.getMessage();
                ok = false;
            }
            final String m = msg;
            final boolean good = ok;
            a.runOnUiThread(() -> {
                Toast.makeText(a, (good ? "✅ " : "⚠️ ") + m, Toast.LENGTH_LONG).show();
                if (good) {
                    Alarm.clear(a);
                    if (done != null) done.run();
                }
            });
        }).start();
    }
}
