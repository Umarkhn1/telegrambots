package uz.sessionspy.alarm;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.HashSet;
import java.util.Set;

/** Всё, что приложение помнит: токен, номер последнего события, брони, статус связи. */
final class Prefs {
    private final SharedPreferences p;

    Prefs(Context ctx) {
        p = ctx.getApplicationContext().getSharedPreferences("sessionspy", Context.MODE_PRIVATE);
    }

    String token() { return p.getString("token", ""); }
    boolean paired() { return !token().isEmpty(); }

    void pair(String token, int seq) {
        p.edit().putString("token", token).putInt("seq", seq).putString("holds", "[]")
                .putString("status", "Связь налаживается…").putLong("lastOk", 0).apply();
    }

    void unpair() {
        p.edit().remove("token").remove("seq").remove("holds").remove("acked")
                .remove("current").putString("status", "").apply();
    }

    int seq() { return p.getInt("seq", 0); }
    void seq(int v) { p.edit().putInt("seq", v).apply(); }

    JSONArray holds() {
        try {
            return new JSONArray(p.getString("holds", "[]"));
        } catch (JSONException e) {
            return new JSONArray();
        }
    }
    String holdsRaw() { return p.getString("holds", "[]"); }
    void holds(JSONArray v) { p.edit().putString("holds", v.toString()).apply(); }

    String status() { return p.getString("status", ""); }
    boolean statusOk() { return p.getBoolean("statusOk", false); }
    void status(String text, boolean ok) {
        SharedPreferences.Editor e = p.edit().putString("status", text).putBoolean("statusOk", ok);
        if (ok) e.putLong("lastOk", System.currentTimeMillis());
        e.apply();
    }
    long lastOk() { return p.getLong("lastOk", 0); }

    boolean ringOnSessions() { return p.getBoolean("ringSessions", true); }
    void ringOnSessions(boolean v) { p.edit().putBoolean("ringSessions", v).apply(); }

    /** Брони, будильник которых уже выключили: продление их не будит заново. */
    Set<String> acked() { return new HashSet<>(p.getStringSet("acked", new HashSet<>())); }
    void ack(String sub, boolean on) {
        if (sub == null || sub.isEmpty()) return;
        Set<String> s = acked();
        if (on) s.add(sub); else s.remove(sub);
        p.edit().putStringSet("acked", s).apply();
    }

    JSONObject current() {
        String raw = p.getString("current", "");
        if (raw.isEmpty()) return null;
        try {
            return new JSONObject(raw);
        } catch (JSONException e) {
            return null;
        }
    }
    void current(JSONObject ev) {
        p.edit().putString("current", ev == null ? "" : ev.toString()).commit();
    }
}
