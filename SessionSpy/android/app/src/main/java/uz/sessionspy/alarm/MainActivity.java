package uz.sessionspy.alarm;

import android.Manifest;
import android.app.Activity;
import android.app.NotificationManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.text.InputType;
import android.view.inputmethod.EditorInfo;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/** Главный экран: связь с ботом, разрешения, текущие брони, проверка будильника. */
public class MainActivity extends Activity {
    private final Handler tick = new Handler(Looper.getMainLooper());
    private Prefs prefs;
    private LinearLayout root, statusBox, warnBox, holdsBox;
    private TextView status;
    private EditText codeInput;
    private String holdsShown = null, warnShown = null;
    private boolean pairedShown;
    private String mediaShown = "";
    private final List<Object[]> timers = new ArrayList<>();   // {TextView, until}

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        prefs = new Prefs(this);
        Alarm.channels(this);
        build();
        handleLink(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        handleLink(intent);
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (prefs.paired()) PollService.start(this);
        if (prefs.paired() != pairedShown || !mediaKey().equals(mediaShown)) build();
        warnShown = null;
        tick.post(refresh);
    }

    @Override
    protected void onPause() {
        tick.removeCallbacks(refresh);
        super.onPause();
    }

    /** sessionspy://pair?code=123456 — кнопка «Привязать телефон» в боте. */
    private void handleLink(Intent intent) {
        Uri data = intent == null ? null : intent.getData();
        if (data == null || !"pair".equals(data.getHost())) return;
        String code = data.getQueryParameter("code");
        if (code == null || code.isEmpty()) return;
        if (prefs.paired()) prefs.unpair();
        build();
        codeInput.setText(code);
        pair(code);
    }

    private void build() {
        pairedShown = prefs.paired();
        mediaShown = mediaKey();
        holdsShown = null;
        warnShown = null;
        root = Ui.column(this);
        int p = Ui.dp(this, 20);
        root.setPadding(p, Ui.dp(this, 32), p, p);

        Ui.add(root, Ui.text(this, "🎟 SessionSpy", 26, Ui.TEXT, true), 0);
        Ui.add(root, Ui.text(this, "Будильник автоброни кино", 15, Ui.MUTED, false), 2);

        statusBox = Ui.card(this);
        Ui.add(root, statusBox, 18);
        status = Ui.text(this, "", 16, Ui.TEXT, false);
        statusBox.addView(status);

        if (!prefs.paired()) {
            LinearLayout c = Ui.card(this);
            Ui.add(root, c, 14);
            c.addView(Ui.text(this, "Привязка к боту", 18, Ui.TEXT, true));
            Ui.add(c, Ui.text(this, "Отправьте боту команду /phone и введите код из ответа. "
                    + "Или нажмите в боте «Привязать телефон».", 15, Ui.MUTED, false), 6);
            codeInput = new EditText(this);
            codeInput.setHint("123 456");
            codeInput.setInputType(InputType.TYPE_CLASS_NUMBER);
            codeInput.setTextSize(26);
            codeInput.setTextColor(Ui.TEXT);
            codeInput.setHintTextColor(0xFF555B66);
            codeInput.setImeOptions(EditorInfo.IME_ACTION_DONE);
            Ui.add(c, codeInput, 8);
            Ui.add(c, Ui.button(this, "Привязать", Ui.ACCENT,
                    v -> pair(codeInput.getText().toString())), 8);
        }

        warnBox = Ui.column(this);
        Ui.add(root, warnBox, 6);
        holdsBox = Ui.column(this);
        Ui.add(root, holdsBox, 6);

        LinearLayout s = Ui.card(this);
        Ui.add(root, s, 14);
        s.addView(Ui.text(this, "Будильник", 18, Ui.TEXT, true));
        Switch sessions = new Switch(this);
        sessions.setText("Звонить и когда просто появились сеансы");
        sessions.setTextColor(Ui.TEXT);
        sessions.setTextSize(15);
        sessions.setChecked(prefs.ringOnSessions());
        sessions.setOnCheckedChangeListener((v, on) -> prefs.ringOnSessions(on));
        Ui.add(s, sessions, 8);
        Ui.add(s, Ui.text(this, "Бронь от бота будит всегда: громко, даже в беззвучном "
                + "режиме, пока не нажмёте «Оплатить» или «Выключить звук».", 14, Ui.MUTED, false), 6);
        Ui.add(s, Ui.button(this, "⏰ Проверить будильник", Ui.ACCENT, v -> testRing()), 12);

        LinearLayout m = Ui.card(this);
        Ui.add(root, m, 14);
        m.addView(Ui.text(this, "Мелодия и обои", 18, Ui.TEXT, true));
        Ui.add(m, Ui.text(this, "🎵 " + (Media.has(this, Media.SOUND) ? "своя мелодия" : "звук будильника телефона")
                + "\n🖼 " + (Media.has(this, Media.WALLPAPER) ? "свои обои" : "красный экран"), 15, Ui.MUTED, false), 6);
        Ui.add(m, Ui.button(this, "🎵 Выбрать мелодию", 0xFF2A2E37, v -> pick("audio/*", 11)), 10);
        Ui.add(m, Ui.button(this, "🖼 Выбрать обои", 0xFF2A2E37, v -> pick("image/*", 12)), 8);
        if (Media.has(this, Media.SOUND) || Media.has(this, Media.WALLPAPER)) {
            Ui.add(m, Ui.button(this, "Вернуть как было", 0xFF2A2E37, v -> {
                Media.reset(this, Media.SOUND);
                Media.reset(this, Media.WALLPAPER);
                build();
            }), 8);
        }

        if (prefs.paired()) {
            Ui.add(root, Ui.button(this, "Отвязать телефон", 0xFF2A2E37, v -> {
                PollService.stop(this);
                Alarm.clear(this);
                prefs.unpair();
                build();
            }), 14);
        }
        TextView ver = Ui.add(root, Ui.text(this, "Версия " + BuildConfig.VERSION_NAME, 12,
                0xFF555B66, false), 18);
        Ui.center(ver);

        ScrollView sv = new ScrollView(this);
        sv.addView(root);
        setContentView(sv);
        refresh.run();
    }

    private final Runnable refresh = new Runnable() {
        @Override
        public void run() {
            tick.removeCallbacks(this);
            showStatus();
            showWarnings();
            showHolds();
            for (Object[] t : timers) {
                ((TextView) t[0]).setText("Сгорит через " + Ui.left((Long) t[1]));
            }
            tick.postDelayed(this, 1000);
        }
    };

    private void showStatus() {
        if (!prefs.paired()) {
            status.setText("⚪ Телефон не привязан к боту");
            status.setTextColor(Ui.MUTED);
            return;
        }
        long ago = (System.currentTimeMillis() - prefs.lastOk()) / 1000;
        boolean fresh = prefs.lastOk() > 0 && ago < 60;
        if (prefs.statusOk() && fresh) {
            status.setText("🟢 На связи с ботом · " + ago + " с назад");
            status.setTextColor(0xFF7EE2A8);
        } else {
            String s = prefs.status().isEmpty() ? "Связь налаживается…" : prefs.status();
            status.setText("🟠 " + s + (prefs.lastOk() > 0 ? "\nПоследняя связь " + (ago / 60) + " мин назад" : ""));
            status.setTextColor(0xFFF5C07A);
        }
    }

    /** Без этих разрешений будильник может не прозвенеть — показываем, что включить. */
    private void showWarnings() {
        StringBuilder key = new StringBuilder();
        boolean notif = Build.VERSION.SDK_INT < 33
                || checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED;
        boolean full = Build.VERSION.SDK_INT < 34
                || getSystemService(NotificationManager.class).canUseFullScreenIntent();
        boolean battery = getSystemService(PowerManager.class).isIgnoringBatteryOptimizations(getPackageName());
        key.append(notif).append(full).append(battery);
        if (key.toString().equals(warnShown)) return;
        warnShown = key.toString();
        warnBox.removeAllViews();
        if (!notif) warn("Разрешите уведомления — без них будильник не покажется.", "Разрешить",
                () -> requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1));
        if (!full) warn("Разрешите показ на весь экран — чтобы будильник включал экран поверх блокировки.",
                "Открыть настройки", () -> startActivity(new Intent(
                        Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, Uri.parse("package:" + getPackageName()))));
        if (!battery) warn("Отключите экономию батареи для приложения — иначе в спящем режиме "
                        + "связь с ботом рвётся и будильник опоздает.", "Отключить экономию",
                () -> startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                        Uri.parse("package:" + getPackageName()))));
    }

    private void warn(String text, String button, Runnable action) {
        LinearLayout c = Ui.card(this);
        c.setBackground(Ui.round(this, 0xFF3A2A12, 14));
        c.addView(Ui.text(this, "⚠️ " + text, 15, 0xFFF5C07A, false));
        Ui.add(c, Ui.button(this, button, Ui.AMBER, v -> {
            try {
                action.run();
            } catch (Exception e) {
                startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.parse("package:" + getPackageName())));
            }
        }), 10);
        Ui.add(warnBox, c, 8);
    }

    private void showHolds() {
        String raw = prefs.holdsRaw();
        if (raw.equals(holdsShown)) return;
        holdsShown = raw;
        holdsBox.removeAllViews();
        timers.clear();
        JSONArray holds = prefs.holds();
        for (int i = 0; i < holds.length(); i++) {
            JSONObject h = holds.optJSONObject(i);
            if (h == null) continue;
            LinearLayout c = Ui.card(this);
            c.setBackground(Ui.round(this, 0xFF14281C, 14));
            c.addView(Ui.text(this, "🎟 " + h.optString("title"), 18, Ui.TEXT, true));
            Ui.add(c, Ui.text(this, h.optString("cinema") + " · " + h.optString("when"), 15, Ui.MUTED, false), 4);
            Ui.add(c, Ui.text(this, h.optString("seats") + "  ·  " + h.optString("total"), 15, Ui.TEXT, false), 4);
            TextView left = Ui.add(c, Ui.text(this, "", 15, 0xFF7EE2A8, true), 6);
            timers.add(new Object[]{left, h.optLong("until")});
            JSONArray pays = h.optJSONArray("pays");
            int n = pays == null ? 0 : pays.length();
            for (int k = 0; k < n; k++) {
                JSONObject pay = pays.optJSONObject(k);
                String url = pay.optString("url");
                String label = n > 1 ? "💳 Оплатить " + (k + 1) + "/" + n + " · " + pay.optString("seats") : "💳 Оплатить";
                Ui.add(c, Ui.button(this, label, Ui.GREEN, v -> Actions.pay(this, url)), 10);
            }
            String sub = h.optString("sub");
            Ui.add(c, Ui.button(this, "✅ Я оплатил", 0xFF2A2E37, v -> Actions.paid(this, sub, null)), 8);
            Ui.add(c, Ui.button(this, "🔓 Снять бронь", 0xFF2A2E37,
                    v -> Actions.release(this, sub, h.optString("seats"), null)), 8);
            Ui.add(holdsBox, c, 8);
        }
    }

    private void pair(String raw) {
        String code = raw.replaceAll("\\D", "");
        if (code.length() != 6) {
            Toast.makeText(this, "Код — 6 цифр из ответа бота на /phone", Toast.LENGTH_LONG).show();
            return;
        }
        Toast.makeText(this, "Привязываю…", Toast.LENGTH_SHORT).show();
        String name = Build.MANUFACTURER + " " + Build.MODEL;
        new Thread(() -> {
            try {
                JSONObject r = Api.pair(code, name);
                prefs.pair(r.getString("token"), r.optInt("seq"));
                runOnUiThread(() -> {
                    Toast.makeText(this, "✅ Телефон привязан", Toast.LENGTH_LONG).show();
                    PollService.start(this);
                    build();
                });
            } catch (Api.Error | JSONException e) {
                runOnUiThread(() -> Toast.makeText(this, "⚠️ " + e.getMessage(), Toast.LENGTH_LONG).show());
            }
        }).start();
    }

    private String mediaKey() {
        return Media.has(this, Media.SOUND) + "/" + Media.has(this, Media.WALLPAPER);
    }

    private void pick(String type, int req) {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType(type);
        try {
            startActivityForResult(i, req);
        } catch (Exception e) {
            Toast.makeText(this, "Не нашёл выбор файлов", Toast.LENGTH_LONG).show();
        }
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        if (res != RESULT_OK || data == null || data.getData() == null) return;
        String name = req == 11 ? Media.SOUND : Media.WALLPAPER;
        try {
            Media.copy(this, data.getData(), name);
            Toast.makeText(this, req == 11 ? "🎵 Мелодия сохранена" : "🖼 Обои сохранены", Toast.LENGTH_LONG).show();
        } catch (Exception e) {
            Toast.makeText(this, "⚠️ " + e.getMessage(), Toast.LENGTH_LONG).show();
        }
        build();
    }

    private void testRing() {
        JSONObject ev = new JSONObject();
        try {
            ev.put("kind", "test").put("sub", "").put("title", "Проверка будильника")
                    .put("cinema", "Так зазвонит, когда бот забронирует места");
        } catch (JSONException ignored) {
        }
        Alarm.ring(this, ev);
    }
}
