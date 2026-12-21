package uz.sessionspy.alarm;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** Запросы к боту: /api/device на Vercel. */
final class Api {
    static final class Error extends Exception {
        final int code;
        Error(int code, String message) {
            super(message);
            this.code = code;
        }
    }

    static JSONObject pair(String code, String name) throws Error {
        JSONObject body = new JSONObject();
        try {
            body.put("code", code).put("name", name);
        } catch (JSONException ignored) {
        }
        return call("POST", "/api/device?op=pair", null, body);
    }

    static JSONObject sync(String token, int after, boolean beat) throws Error {
        return call("GET", "/api/device?op=sync&after=" + after + (beat ? "&beat=1" : ""), token, null);
    }

    static JSONObject act(String token, String action, String sub) throws Error {
        JSONObject body = new JSONObject();
        try {
            body.put("action", action).put("sub", sub);
        } catch (JSONException ignored) {
        }
        return call("POST", "/api/device?op=act", token, body);
    }

    private static JSONObject call(String method, String path, String token, JSONObject body) throws Error {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(BuildConfig.SERVER + path).openConnection();
            c.setRequestMethod(method);
            c.setConnectTimeout(10_000);
            c.setReadTimeout(method.equals("POST") ? 90_000 : 15_000);
            c.setRequestProperty("Accept", "application/json");
            c.setRequestProperty("User-Agent", "SessionSpy-Android/" + BuildConfig.VERSION_NAME);
            if (token != null) c.setRequestProperty("Authorization", "Bearer " + token);
            if (body != null) {
                byte[] raw = body.toString().getBytes(StandardCharsets.UTF_8);
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                c.setFixedLengthStreamingMode(raw.length);
                try (OutputStream o = c.getOutputStream()) {
                    o.write(raw);
                }
            }
            int code = c.getResponseCode();
            InputStream in = code < 400 ? c.getInputStream() : c.getErrorStream();
            String text = read(in);
            String type = String.valueOf(c.getContentType());
            if (!type.contains("json")) {
                if (text.contains("Security Checkpoint") || text.contains("verifying your browser")) {
                    throw new Error(code, "Vercel проверяет эту сеть как подозрительную — попробуйте мобильный интернет");
                }
                throw new Error(code, "Сервер ответил " + code);
            }
            JSONObject json = new JSONObject(text);
            if (code >= 400) {
                throw new Error(code, json.optString("error", json.optString("message", "ошибка " + code)));
            }
            return json;
        } catch (Error e) {
            throw e;
        } catch (Exception e) {
            throw new Error(0, "Нет связи с ботом");
        } finally {
            if (c != null) c.disconnect();
        }
    }

    private static String read(InputStream in) throws java.io.IOException {
        if (in == null) return "";
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        int n;
        while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        in.close();
        return out.toString("UTF-8");
    }
}
