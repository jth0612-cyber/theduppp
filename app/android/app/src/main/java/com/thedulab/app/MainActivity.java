package com.thedulab.app;

import android.os.Bundle;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;

import com.getcapacitor.BridgeActivity;
import com.getcapacitor.BridgeWebViewClient;

public class MainActivity extends BridgeActivity {

    @Override
    public void onCreate(Bundle savedInstanceState) {
        registerPlugin(DndPlugin.class);      // 집중하는 동안 방해 금지 (이 앱에만 있는 플러그인)
        super.onCreate(savedInstanceState);
        // Capacitor 는 서버가 오류 상태(404, 403, 413, 429 등)로 답해도 '연결 없음' 화면을 띄운다.
        // 그런 답에는 사이트가 보낸 안내 화면이 들어 있으니 그대로 보여 주고,
        // 서버에 닿지 못한 경우(502, 503, 504 와 연결 실패)에만 '연결 없음' 화면을 쓴다.
        bridge.setWebViewClient(new BridgeWebViewClient(bridge) {
            @Override
            public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse errorResponse) {
                int status = errorResponse.getStatusCode();
                if (status == 502 || status == 503 || status == 504) {
                    super.onReceivedHttpError(view, request, errorResponse);
                }
            }
        });
    }
}
