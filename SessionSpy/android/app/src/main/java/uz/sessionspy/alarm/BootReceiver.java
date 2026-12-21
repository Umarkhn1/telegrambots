package uz.sessionspy.alarm;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Запуск связи после перезагрузки и обновления; кнопка «Стоп» в уведомлении. */
public class BootReceiver extends BroadcastReceiver {
    static final String ACTION_STOP = "uz.sessionspy.alarm.STOP";

    @Override
    public void onReceive(Context ctx, Intent intent) {
        if (ACTION_STOP.equals(intent.getAction())) {
            Alarm.stop(ctx, true);
            return;
        }
        if (new Prefs(ctx).paired()) PollService.start(ctx);
    }
}
