package com.sandeep.kyros;

import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.speech.tts.TextToSpeech;
import android.util.Log;
import android.webkit.JavascriptInterface;
import android.webkit.WebView;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.Locale;

/**
 * KyrosBridge
 * -----------
 * Registered as window.KyrosBridge on the Capacitor WebView. Exposes:
 *   - wake word callback registration (KyrosWakeWordService calls back)
 *   - TTS (speak)
 *   - accessibility (readScreen, tap, swipe, type, pressKey)
 *   - app opening
 *   - network fetch (for client-side API calls when no native fetch)
 *   - key/value preferences (API keys, github token, wake word enabled)
 *   - accessibility service state
 */
public class KyrosBridge {

    private static final String TAG = "KyrosBridge";
    private static KyrosBridge instance;

    private final WebView webView;
    private final Context context;
    private final SharedPreferences prefs;

    private TextToSpeech tts;
    private boolean ttsReady = false;

    public interface WakeWordCallback {
        void onWakeWord(String phrase);
    }
    public static WakeWordCallback onWakeWord;

    public KyrosBridge(WebView webView, Context context) {
        this.webView = webView;
        this.context = context;
        this.prefs = context.getSharedPreferences("kyros_prefs", Context.MODE_PRIVATE);
        instance = this;
        KyrosWakeWordService.onWakeWord = new KyrosWakeWordService.WakeWordCallback() {
            @Override
            public void onWakeWord(String phrase) {
                String safe = phrase == null ? "" : phrase.toLowerCase(Locale.ROOT)
                        .replace("\\", " ").replace("'", " ").replace("\n", " ").replace("\r", " ");
                postToWebview("window.onKyrosWakeWord && window.onKyrosWakeWord('" + safe + "');");
            }
        };
        initTts();
    }

    private void initTts() {
        tts = new TextToSpeech(context, status -> {
            if (status == TextToSpeech.SUCCESS) {
                ttsReady = true;
                Locale l = new Locale("en", "IN");
                if (tts.isLanguageAvailable(l) >= TextToSpeech.LANG_AVAILABLE) tts.setLanguage(l);
                Log.i(TAG, "TTS ready");
            } else {
                Log.w(TAG, "TTS init failed: " + status);
            }
        });
    }

    @JavascriptInterface
    public void postToWebview(String js) {
        if (webView == null) return;
        webView.post(() -> webView.evaluateJavascript(js, null));
    }

    /* ---------- wake word toggle ---------- */
    @JavascriptInterface
    public boolean getWakeWordEnabled() {
        return prefs.getBoolean("wake_word_enabled", true);
    }
    @JavascriptInterface
    public void setWakeWordEnabled(boolean enabled) {
        prefs.edit().putBoolean("wake_word_enabled", enabled).apply();
        Intent toggle = new Intent(context, KyrosWakeWordService.class);
        toggle.setAction("com.sandeep.kyros.TOGGLE_WAKE");
        toggle.putExtra("enabled", enabled);
        if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.O) {
            context.startForegroundService(toggle);
        } else {
            context.startService(toggle);
        }
    }

    /* ---------- keys ---------- */
    @JavascriptInterface
    public String getKey(String provider) {
        return prefs.getString("kyros_key_" + provider, "");
    }
    @JavascriptInterface
    public void setKey(String provider, String value) {
        prefs.edit().putString("kyros_key_" + provider, value).apply();
    }
    @JavascriptInterface
    public String getGithubToken() {
        return prefs.getString("kyros_github_token", "");
    }
    @JavascriptInterface
    public void setGithubToken(String value) {
        prefs.edit().putString("kyros_github_token", value).apply();
    }
    @JavascriptInterface
    public String getModel(String provider) {
        return prefs.getString("kyros_model_" + provider, "");
    }
    @JavascriptInterface
    public void setModel(String provider, String value) {
        prefs.edit().putString("kyros_model_" + provider, value).apply();
    }

    /* ---------- TTS ---------- */
    @JavascriptInterface
    public void speak(String text) {
        if (tts == null || !ttsReady) return;
        tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "kyros_tts");
    }
    @JavascriptInterface
    public boolean isTtsReady() { return ttsReady; }

    /* ---------- accessibility state ---------- */
    @JavascriptInterface
    public boolean accessibilityBound() {
        return com.sandeep.kyros.KyrosAccessibilityService.bound;
    }
    @JavascriptInterface
    public String readScreen() {
        return com.sandeep.kyros.KyrosAccessibilityService.readScreen();
    }

    /* ---------- app open ---------- */
    @JavascriptInterface
    public void openApp(String pkg) {
        Intent launch = context.getPackageManager().getLaunchIntentForPackage(pkg);
        if (launch != null) {
            launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(launch);
        }
    }

    /* ---------- expose to JS ---------- */
    public static KyrosBridge getInstance() { return instance; }
}
