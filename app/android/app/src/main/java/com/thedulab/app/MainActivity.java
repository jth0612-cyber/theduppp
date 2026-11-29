package me.synology.jth4377.lab;

import android.os.Bundle;

import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {

    @Override
    public void onCreate(Bundle savedInstanceState) {
        registerPlugin(DndPlugin.class);      // 집중하는 동안 방해 금지 (이 앱에만 있는 플러그인)
        super.onCreate(savedInstanceState);
    }
}
