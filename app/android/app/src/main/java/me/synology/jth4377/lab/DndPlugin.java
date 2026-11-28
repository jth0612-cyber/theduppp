package me.synology.jth4377.lab;

import android.app.NotificationManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.provider.Settings;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * 집중하는 동안 방해 금지. 웹 화면(lms/static/app_native.js)이 집중을 시작할 때 켜고 끝날 때 끈다.
 *
 * 학생이 설정에서 "방해 금지 접근"을 허용해야 동작한다. 허용하지 않았으면 아무것도 하지 않는다.
 * 우리가 켠 것만 끈다: 학생이 직접 켜 둔 방해 금지는 건드리지 않는다 (mine 으로 기억).
 * 안드로이드 15부터는 기기 전체 설정이 아니라 이 앱 이름의 "모드"로 켜지고 꺼진다 (시스템이 알아서 바꿔 준다).
 */
@CapacitorPlugin(name = "Dnd")
public class DndPlugin extends Plugin {

    private NotificationManager nm() {
        return (NotificationManager) getContext().getSystemService(Context.NOTIFICATION_SERVICE);
    }

    private SharedPreferences prefs() {
        return getContext().getSharedPreferences("dnd", Context.MODE_PRIVATE);
    }

    private JSObject state() {
        JSObject r = new JSObject();
        r.put("granted", nm().isNotificationPolicyAccessGranted());
        r.put("on", prefs().getBoolean("mine", false));
        return r;
    }

    private void apply(boolean on) {
        NotificationManager m = nm();
        if (!m.isNotificationPolicyAccessGranted()) return;
        boolean mine = prefs().getBoolean("mine", false);
        if (on && !mine && m.getCurrentInterruptionFilter() == NotificationManager.INTERRUPTION_FILTER_ALL) {
            m.setInterruptionFilter(NotificationManager.INTERRUPTION_FILTER_PRIORITY);   // 알람과 학생이 정해 둔 중요 연락은 울린다
            prefs().edit().putBoolean("mine", true).apply();
        } else if (!on && mine) {
            m.setInterruptionFilter(NotificationManager.INTERRUPTION_FILTER_ALL);
            prefs().edit().putBoolean("mine", false).apply();
        }
    }

    @PluginMethod
    public void status(PluginCall call) {
        call.resolve(state());
    }

    /** 설정의 "방해 금지 접근" 화면을 연다. 허용 여부는 돌아온 뒤 status 로 확인한다. */
    @PluginMethod
    public void request(PluginCall call) {
        getContext().startActivity(new Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        call.resolve();
    }

    @PluginMethod
    public void set(PluginCall call) {
        apply(Boolean.TRUE.equals(call.getBoolean("on", false)));
        call.resolve(state());
    }

    /** 앱을 닫으면 집중도 끝나므로 방해 금지를 남겨 두지 않는다. */
    @Override
    protected void handleOnDestroy() {
        apply(false);
    }
}
