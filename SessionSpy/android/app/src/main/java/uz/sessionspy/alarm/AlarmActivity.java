package uz.sessionspy.alarm;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.KeyEvent;
import android.view.WindowManager;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

/** Экран будильника поверх блокировки: что случилось, сколько осталось, кнопки. */
public class AlarmActivity extends Activity {
    private final Handler tick = new Handler(Looper.getMainLooper());
    private TextView countdown, headline;
    private JSONObject ev;
    private String shown = "";

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        setShowWhenLocked(true);
        setTurnScreenOn(true);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        build();
    }

    @Override
    protected void onResume() {
        super.onResume();
        build();
        tick.post(update);
    }

    @Override
    protected void onPause() {
        tick.removeCallbacks(update);
        super.onPause();
    }

    private final Runnable update = new Runnable() {
        @Override
        public void run() {
            JSONObject cur = new Prefs(AlarmActivity.this).current();
            if (cur == null) {          // бронь оплатили или сняли
                finish();
                return;
            }
            if (!cur.toString().equals(shown)) build();
            if (countdown != null && ev.optLong("until") > 0) {
                countdown.setText("Бронь сгорит через " + Ui.left(ev.optLong("until")));
            }
            if (headline != null && !Alarm.ringing()) headline.setText(Alarm.headline(ev).replace("!", ""));
            tick.postDelayed(this, 1000);
        }
    };

    private void build() {
        ev = new Prefs(this).current();
        if (ev == null) {
            finish();
            return;
        }
        shown = ev.toString();
        String kind = ev.optString("kind");
        LinearLayout col = Ui.column(this);
        int p = Ui.dp(this, 24);
        col.setPadding(p, Ui.dp(this, 48), p, p);

        headline = Ui.add(col, Ui.text(this, Alarm.headline(ev), 30, 0xFFFFFFFF, true), 0);
        Ui.center(headline);
        TextView title = Ui.add(col, Ui.text(this, ev.optString("title"), 22, 0xFFFFFFFF, true), 18);
        Ui.center(title);
        String details = join(ev.optString("cinema"), ev.optString("when"));
        if (!ev.optString("seats").isEmpty()) details += "\n" + ev.optString("seats");
        if (!ev.optString("total").isEmpty()) details += " · " + ev.optString("total");
        TextView d = Ui.add(col, Ui.text(this, details, 17, 0xFFFFE4E1, false), 10);
        Ui.center(d);
        countdown = null;
        if (ev.optLong("until") > 0) {
            countdown = Ui.add(col, Ui.text(this, "", 20, 0xFFFFFFFF, true), 14);
            Ui.center(countdown);
        }

        String sub = ev.optString("sub");
        if ("booked".equals(kind)) {
            JSONArray pays = ev.optJSONArray("pays");
            if (pays != null && pays.length() > 0) {
                for (int i = 0; i < pays.length(); i++) {
                    JSONObject pay = pays.optJSONObject(i);
                    String label = pays.length() > 1
                            ? "💳 Оплатить " + (i + 1) + "/" + pays.length() + " · " + pay.optString("seats")
                            : "💳 Оплатить";
                    String url = pay.optString("url");
                    Ui.add(col, Ui.button(this, label, Ui.GREEN, v -> Actions.pay(this, url)), 12);
                }
            } else if (!ev.optString("url").isEmpty()) {
                Ui.add(col, Ui.button(this, "💳 Оплатить", Ui.GREEN,
                        v -> Actions.pay(this, ev.optString("url"))), 24);
            }
        } else if ("sessions".equals(kind) && !ev.optString("url").isEmpty()) {
            Ui.add(col, Ui.button(this, "🎬 Открыть сеансы", Ui.GREEN,
                    v -> Actions.pay(this, ev.optString("url"))), 24);
        }

        Ui.add(col, Ui.button(this, "🔕 Выключить звук", 0xFF5A1814, v -> Alarm.stop(this, true)), 24);
        if ("booked".equals(kind)) {
            Ui.add(col, Ui.button(this, "✅ Я оплатил", 0xFF5A1814,
                    v -> Actions.paid(this, sub, this::finish)), 12);
            Ui.add(col, Ui.button(this, "🔓 Снять бронь", 0xFF5A1814,
                    v -> Actions.release(this, sub, ev.optString("seats"), this::finish)), 12);
        }
        Ui.add(col, Ui.button(this, "Закрыть", 0xFF3A0E0B, v -> {
            Alarm.stop(this, true);
            if (!"booked".equals(kind)) new Prefs(this).current(null);
            finish();
        }), 12);

        ScrollView sv = new ScrollView(this);
        sv.addView(col);
        setContentView(sv);
    }

    private static String join(String a, String b) {
        if (a.isEmpty()) return b;
        if (b.isEmpty()) return a;
        return a + " · " + b;
    }

    /** Кнопки громкости глушат звук, как у обычного будильника. */
    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (keyCode == KeyEvent.KEYCODE_VOLUME_DOWN || keyCode == KeyEvent.KEYCODE_VOLUME_UP) {
            Alarm.stop(this, true);
            return true;
        }
        return super.onKeyDown(keyCode, event);
    }
}
