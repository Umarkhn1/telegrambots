package uz.sessionspy.alarm;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;

/**
 * Своя мелодия и обои будильника. Лежат в папке приложения:
 * Android/data/uz.sessionspy.alarm/files/alarm_sound и alarm_wallpaper —
 * туда их кладёт выбор в приложении (или adb push).
 */
final class Media {
    static final String SOUND = "alarm_sound";
    static final String WALLPAPER = "alarm_wallpaper";

    static File file(Context ctx, String name) {
        File dir = ctx.getExternalFilesDir(null);
        if (dir == null) dir = ctx.getFilesDir();
        return new File(dir, name);
    }

    static boolean has(Context ctx, String name) {
        File f = file(ctx, name);
        return f.isFile() && f.length() > 0;
    }

    static void copy(Context ctx, Uri from, String name) throws Exception {
        File tmp = file(ctx, name + ".tmp");
        try (InputStream in = ctx.getContentResolver().openInputStream(from);
             OutputStream out = new FileOutputStream(tmp)) {
            if (in == null) throw new Exception("файл не открылся");
            byte[] buf = new byte[65536];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        }
        File dst = file(ctx, name);
        if (!tmp.renameTo(dst)) throw new Exception("не смог сохранить");
    }

    static void reset(Context ctx, String name) {
        //noinspection ResultOfMethodCallIgnored
        file(ctx, name).delete();
    }

    /** Обои под размер экрана, без лишней памяти. */
    static Bitmap wallpaper(Context ctx) {
        if (!has(ctx, WALLPAPER)) return null;
        String path = file(ctx, WALLPAPER).getPath();
        BitmapFactory.Options o = new BitmapFactory.Options();
        o.inJustDecodeBounds = true;
        BitmapFactory.decodeFile(path, o);
        int want = ctx.getResources().getDisplayMetrics().heightPixels;
        int sample = 1;
        while (o.outHeight / (sample * 2) >= want) sample *= 2;
        o = new BitmapFactory.Options();
        o.inSampleSize = sample;
        return BitmapFactory.decodeFile(path, o);
    }
}
