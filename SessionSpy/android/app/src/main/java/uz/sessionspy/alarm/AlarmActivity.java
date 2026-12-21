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
        Alarm.hideBanner(this);
        build();
        tick.post(update);
    }

    @Override
    protected void onPause() {
        tick.removeCallbacks(update);
        Alarm.quietBanner(this);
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

        Ui.add(col, Ui.button(this, "🔕 Выключить звук", dark(), v -> Alarm.stop(this, true)), 24);
        if ("booked".equals(kind)) {
            Ui.add(col, Ui.button(this, "✅ Я оплатил", dark(),
                    v -> Actions.paid(this, sub, this::finish)), 12);
            Ui.add(col, Ui.button(this, "🔓 Снять бронь", dark(),
                    v -> Actions.release(this, sub, ev.optString("seats"), this::finish)), 12);
        }
        Ui.add(col, Ui.button(this, "Закрыть", darker(), v -> {
            Alarm.stop(this, true);
            if (!"booked".equals(kind)) new Prefs(this).current(null);
            finish();
        }), 12);

        ScrollView sv = new ScrollView(this);
        sv.addView(col);
        android.graphics.Bitmap wall = Media.wallpaper(this);
        if (wall == null) {
            setContentView(sv);
            return;
        }
        // обои на весь экран, сверху затемнение — чтобы текст и кнопки читались
        android.widget.FrameLayout frame = new android.widget.FrameLayout(this);
        android.widget.ImageView img = new android.widget.ImageView(this);
        img.setScaleType(android.widget.ImageView.ScaleType.CENTER_CROP);
        img.setImageBitmap(wall);
        frame.addView(img, -1, -1);
        android.view.View shade = new android.view.View(this);
        shade.setBackgroundColor(0x8C000000);
        frame.addView(shade, -1, -1);
        frame.addView(sv, -1, -1);
        getWindow().setStatusBarColor(0xFF000000);
        getWindow().setNavigationBarColor(0xFF000000);
        setContentView(frame);
    }

    private int dark() {
        return Media.has(this, Media.WALLPAPER) ? 0xB3101418 : 0xFF5A1814;
    }

    private int darker() {
        return Media.has(this, Media.WALLPAPER) ? 0xCC000000 : 0xFF3A0E0B;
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
