package com.sandeep.kyros;

import android.os.Bundle;
import android.webkit.WebView;

import com.getcapacitor.BridgeActivity;

/**
 * MainActivity
 * ------------
 * Entry activity. Registers KyrosJsApi as every JavaScript bridge name the
 * www/index.html client brain expects (KyrosBridge, KyrosSettings,
 * KyrosControl, KyrosApps, KyrosDevice, KyrosNet, KyrosOrb, KyrosMic,
 * KyrosTTS, KyrosSession) so the standalone client can call native Android
 * APIs without any Python server.
 */
public class MainActivity extends BridgeActivity {

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // The Capacitor WebView is available via the Bridge after
        // super.onCreate(). Register the native JS API under every name the
        // client-side JS addresses.
        WebView wv = getBridge() != null ? getBridge().getWebView() : null;
        if (wv != null) {
            KyrosJsApi api = new KyrosJsApi(wv, this);
            String[] names = {
                "KyrosBridge",
                "KyrosSettings",
                "KyrosControl",
                "KyrosApps",
                "KyrosDevice",
                "KyrosNet",
                "KyrosOrb",
                "KyrosMic",
                "KyrosTTS",
                "KyrosSession"
            };
            for (String name : names) {
                wv.addJavascriptInterface(api, name);
            }
        }
    }
}
