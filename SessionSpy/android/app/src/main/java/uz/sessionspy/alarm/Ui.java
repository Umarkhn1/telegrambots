package uz.sessionspy.alarm;

import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Вёрстка кодом: приложение маленькое, ресурсы разметки ему не нужны. */
final class Ui {
    static final int BG = 0xFF0F1115, CARD = 0xFF1A1D24, TEXT = 0xFFE7E9EE, MUTED = 0xFF9AA1AD,
            ACCENT = 0xFF3D7DFF, GREEN = 0xFF2E9E5B, RED = 0xFFB3261E, AMBER = 0xFFB7791F;

    static int dp(Context c, float v) {
        return Math.round(v * c.getResources().getDisplayMetrics().density);
    }

    static TextView text(Context c, String s, float sp, int color, boolean bold) {
        TextView t = new TextView(c);
        t.setText(s);
        t.setTextSize(sp);
        t.setTextColor(color);
        if (bold) t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setLineSpacing(0, 1.15f);
        return t;
    }

    static Button button(Context c, String s, int color, View.OnClickListener l) {
        Button b = new Button(c);
        b.setText(s);
        b.setAllCaps(false);
        b.setTextSize(16);
        b.setTextColor(Color.WHITE);
        b.setBackground(round(c, color, 12));
        b.setPadding(dp(c, 16), dp(c, 12), dp(c, 16), dp(c, 12));
        b.setOnClickListener(l);
        return b;
    }

    static GradientDrawable round(Context c, int color, float radiusDp) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(color);
        g.setCornerRadius(dp(c, radiusDp));
        return g;
    }

    static LinearLayout column(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.VERTICAL);
        return l;
    }

    static LinearLayout card(Context c) {
        LinearLayout l = column(c);
        l.setBackground(round(c, CARD, 14));
        int p = dp(c, 16);
        l.setPadding(p, p, p, p);
        return l;
    }

    /** Добавить с отступом сверху. */
    static <T extends View> T add(LinearLayout parent, T v, int topDp) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(parent.getContext(), topDp);
        parent.addView(v, lp);
        return v;
    }

    static String left(long untilSec) {
        long s = Math.max(0, untilSec - System.currentTimeMillis() / 1000);
        return String.format(java.util.Locale.ROOT, "%d:%02d", s / 60, s % 60);
    }

    static void center(TextView t) {
        t.setGravity(Gravity.CENTER_HORIZONTAL);
    }
}
