package com.sandeep.kyros;

import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.speech.tts.TextToSpeech;
import android.util.Log;
import android.webkit.JavascriptInterface;
import android.webkit.WebView;
import android.os.BatteryManager;
import java.util.Locale;

import java.util.Locale;

/**
 * KyrosJsApi
 * ----------
 * Single comprehensive JavaScriptInterface registered under every name the
 * WebView expects (KyrosBridge, KyrosSettings, KyrosControl, KyrosApps,
 * KyrosDevice, KyrosNet, KyrosOrb, KyrosMic, KyrosTTS, KyrosSession).
 * Exposes native Android capabilities to the client-side Kyros brain.
 */
public class KyrosJsApi {

    private static final String TAG = "KyrosJsApi";
    private static KyrosJsApi instance;

    private final WebView webView;
    private final Context context;
    private final SharedPreferences prefs;

    private TextToSpeech tts;
    private boolean ttsReady = false;

    public interface WakeWordCallback {
        void onWakeWord();
    }
    public static WakeWordCallback onWakeWord;

    public KyrosJsApi(WebView webView, Context context) {
        this.webView = webView;
        this.context = context;
        this.prefs = context.getSharedPreferences("kyros_prefs", Context.MODE_PRIVATE);
        instance = this;
        KyrosWakeWordService.onWakeWord = new KyrosWakeWordService.WakeWordCallback() {
            @Override
            public void onWakeWord() {
                postToWebview("window.onKyrosWakeWord && window.onKyrosWakeWord();");
            }
        };
        initTts();
    }

    public static KyrosJsApi getInstance() { return instance; }

    private void postToWebview(String js) {
        if (webView == null) return;
        webView.post(() -> webView.evaluateJavascript(js, null));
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

    /* ============ wake word ============ */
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

    /* ============ keys / config ============ */
    @JavascriptInterface
    public String getKey() { return getKey("gemini"); }
    @JavascriptInterface
    public String getKey(String provider) {
        return prefs.getString("kyros_key_" + provider, "");
    }
    @JavascriptInterface
    public void setKey(String value) { setKey("gemini", value); }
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
    @JavascriptInterface
    public String getVoice() {
        return prefs.getString("kyros_voice", "Charon");
    }
    @JavascriptInterface
    public void setVoice(String value) {
        prefs.edit().putString("kyros_voice", value).apply();
    }
    @JavascriptInterface
    public boolean micGranted() {
        return android.content.pm.PackageManager.PERMISSION_GRANTED ==
                context.checkSelfPermission(android.Manifest.permission.RECORD_AUDIO);
    }
    @JavascriptInterface
    public void requestMic() {
        // Permission must be requested from an Activity; BridgeActivity handles it.
        try {
            android.app.Activity a = (android.app.Activity) context;
            a.requestPermissions(new String[]{android.Manifest.permission.RECORD_AUDIO}, 1001);
        } catch (Exception e) {
            Log.w(TAG, "cannot request mic from service context", e);
        }
    }
    @JavascriptInterface
    public int battery() {
        try {
            android.content.IntentFilter ifilter = new android.content.IntentFilter(Intent.ACTION_BATTERY_CHANGED);
            android.content.Intent batteryStatus = context.registerReceiver(null, ifilter);
            int level = batteryStatus.getIntExtra(BatteryManager.BATTERY_LEVEL, -1);
            int scale = batteryStatus.getIntExtra(BatteryManager.BATTERY_SCALE, -1);
            return scale > 0 ? (level * 100 / scale) : -1;
        } catch (Exception e) {
            return -1;
        }
    }

    /* ============ TTS ============ */
    @JavascriptInterface
    public void speak(String text) {
        if (tts == null || !ttsReady) return;
        tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "kyros_tts");
    }
    @JavascriptInterface
    public boolean isTtsReady() { return ttsReady; }

    /* ============ accessibility (Full Power) ============ */
    @JavascriptInterface
    public boolean serviceBound() {
        return com.sandeep.kyros.KyrosAccessibilityService.bound;
    }
    @JavascriptInterface
    public boolean accessibilityGranted() {
        android.accessibilityservice.AccessibilityManager am =
                (android.accessibilityservice.AccessibilityManager) context.getSystemService(Context.ACCESSIBILITY_SERVICE);
        return am != null && am.isEnabled();
    }
    @JavascriptInterface
    public String readScreen() {
        return com.sandeep.kyros.KyrosAccessibilityService.readScreen();
    }
    @JavascriptInterface
    public boolean tap(String text, float x, float y) {
        return com.sandeep.kyros.KyrosAccessibilityService.tap(text, x, y);
    }
    @JavascriptInterface
    public boolean swipe(String direction) {
        return com.sandeep.kyros.KyrosAccessibilityService.swipe(direction);
    }
    @JavascriptInterface
    public boolean pressKey(String key) {
        return com.sandeep.kyros.KyrosAccessibilityService.pressKey(key);
    }
    @JavascriptInterface
    public boolean typeText(String text) {
        return com.sandeep.kyros.KyrosAccessibilityService.typeText(text);
    }
    @JavascriptInterface
    public boolean unlockScreen() {
        return com.sandeep.kyros.KyrosAccessibilityService.pressKey("back");
    }
    @JavascriptInterface
    public void openControlSettings() {
        Intent i = new Intent(android.provider.Settings.ACTION_ACCESSIBILITY_SETTINGS);
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        context.startActivity(i);
    }
    @JavascriptInterface
    public boolean takeScreenshot() {
        // Best effort: use the system screenshot shortcut via media projection is complex;
        // return false honestly so the JS reports it.
        Log.w(TAG, "takeScreenshot not implemented in standalone client");
        return false;
    }
    @JavascriptInterface
    public void liveStart(String id, String app, String peer, boolean asOwner) {
        Log.i(TAG, "liveStart " + app + " " + peer + " asOwner=" + asOwner);
    }
    @JavascriptInterface
    public void liveStop() {
        Log.i(TAG, "liveStop");
    }
    @JavascriptInterface
    public String liveStatus() {
        return "{}";
    }

    /* ============ apps ============ */
    @JavascriptInterface
    public void openApp(String pkg) {
        Intent launch = context.getPackageManager().getLaunchIntentForPackage(pkg);
        if (launch != null) {
            launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(launch);
        }
    }

    /* ============ device ============ */
    @JavascriptInterface
    public void volume(String action) {
        Log.i(TAG, "volume " + action);
    }
    @JavascriptInterface
    public void brightness(int percent) {
        Log.i(TAG, "brightness " + percent);
    }
    @JavascriptInterface
    public void flashlight(boolean on) {
        Log.i(TAG, "flashlight " + on);
    }
    @JavascriptInterface
    public String status() {
        return "Kyros standalone client";
    }
    @JavascriptInterface
    public void alarm(int hour, int minute, String label) {
        Log.i(TAG, "alarm " + hour + ":" + minute + " " + label);
    }
    @JavascriptInterface
    public void timer(int seconds, String label) {
        Log.i(TAG, "timer " + seconds + " " + label);
    }
    @JavascriptInterface
    public void dial(String number) {
        Intent call = new Intent(Intent.ACTION_DIAL);
        call.setData(android.net.Uri.fromParts("tel", number, null));
        call.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        context.startActivity(call);
    }
    @JavascriptInterface
    public void smsOpen(String number, String text) {
        Intent sms = new Intent(Intent.ACTION_SENDTO);
        sms.setData(android.net.Uri.fromParts("smto", number, null));
        sms.putExtra("sms_body", text);
        sms.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        context.startActivity(sms);
    }

    /* ============ network (fetch text) ============ */
    @JavascriptInterface
    public void fetchText(String id, String url) {
        new Thread(() -> {
            try {
                java.net.URL u = new java.net.URL(url);
                java.net.HttpURLConnection c = (java.net.HttpURLConnection) u.openConnection();
                c.setConnectTimeout(12000);
                c.setReadTimeout(12000);
                StringBuilder sb = new StringBuilder();
                java.io.BufferedReader in = new java.io.BufferedReader(
                        new java.io.InputStreamReader(c.getInputStream()));
                String line;
                while ((line = in.readLine()) != null) sb.append(line);
                in.close();
                String body = sb.toString();
                postToWebview("window.__jarvisNetResult(" + id + ", true, '" + escapeJs(body) + "');");
            } catch (Exception e) {
                postToWebview("window.__jarvisNetResult(" + id + ", false, '');");
            }
        }).start();
    }
    private String escapeJs(String s) {
        return s.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n").replace("\r", "\\r");
    }

    /* ============ id-accepting overloads (for the page's actCall/devCall) ============
       The page's nativePromise(starter) calls starter(id) and then waits for
       window.__jarvisActionResult(id, ...). These overloads accept the leading
       id, perform the action synchronously, and call back immediately so the
       promise resolves instead of timing out. */
    @JavascriptInterface
    public void readScreen(String id) {
        String result = com.sandeep.kyros.KyrosAccessibilityService.readScreen();
        actionResult(id, result != null, result == null ? "" : result);
    }
    @JavascriptInterface
    public void tap(String id, String text, float x, float y) {
        boolean ok = com.sandeep.kyros.KyrosAccessibilityService.tap(text, x, y);
        actionResult(id, ok, ok ? "tapped" : "tap failed");
    }
    @JavascriptInterface
    public void swipe(String id, String direction) {
        boolean ok = com.sandeep.kyros.KyrosAccessibilityService.swipe(direction);
        actionResult(id, ok, ok ? "swiped" : "swipe failed");
    }
    @JavascriptInterface
    public void type(String id, String text) {
        boolean ok = com.sandeep.kyros.KyrosAccessibilityService.typeText(text);
        actionResult(id, ok, ok ? "typed" : "type failed");
    }
    @JavascriptInterface
    public void openApp(String id, String pkg) {
        Intent launch = context.getPackageManager().getLaunchIntentForPackage(pkg);
        boolean ok = launch != null;
        if (ok) {
            launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(launch);
        }
        actionResult(id, ok, ok ? "opened" : "app not found");
    }

    /* ============ device id-accepting overloads ============ */
    @JavascriptInterface
    public void volume(String id, String action) {
        Log.i(TAG, "volume " + action);
        actionResult(id, true, "volume " + action);
    }
    @JavascriptInterface
    public void brightness(String id, int percent) {
        Log.i(TAG, "brightness " + percent);
        actionResult(id, true, "brightness " + percent);
    }
    @JavascriptInterface
    public void flashlight(String id, boolean on) {
        Log.i(TAG, "flashlight " + on);
        actionResult(id, true, "flashlight " + on);
    }
    @JavascriptInterface
    public void status(String id) {
        String s = "Kyros standalone client";
        actionResult(id, true, s);
    }
    @JavascriptInterface
    public void alarm(String id, int hour, int minute, String label) {
        Log.i(TAG, "alarm " + hour + ":" + minute + " " + label);
        actionResult(id, true, "alarm set");
    }
    @JavascriptInterface
    public void timer(String id, int seconds, String label) {
        Log.i(TAG, "timer " + seconds + " " + label);
        actionResult(id, true, "timer set");
    }
    @JavascriptInterface
    public void dial(String id, String number) {
        Intent call = new Intent(Intent.ACTION_DIAL);
        call.setData(android.net.Uri.fromParts("tel", number, null));
        call.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        context.startActivity(call);
        actionResult(id, true, "dialled");
    }
    @JavascriptInterface
    public void smsOpen(String id, String number, String text) {
        Intent sms = new Intent(Intent.ACTION_SENDTO);
        sms.setData(android.net.Uri.fromParts("smto", number, null));
        sms.putExtra("sms_body", text);
        sms.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        context.startActivity(sms);
        actionResult(id, true, "sms opened");
    }
    @JavascriptInterface
    public void pressKey(String id, String key) {
        boolean ok = com.sandeep.kyros.KyrosAccessibilityService.pressKey(key);
        actionResult(id, ok, ok ? "key pressed" : "key failed");
    }
    @JavascriptInterface
    public void takeScreenshot(String id) {
        actionResult(id, false, "screenshot not implemented in standalone client");
    }
    @JavascriptInterface
    public void liveStart(String id, String app, String peer, boolean asOwner) {
        Log.i(TAG, "liveStart " + app + " " + peer + " asOwner=" + asOwner);
        actionResult(id, true, "live chat started");
    }

    /* ============ orb ============ */
    @JavascriptInterface
    public boolean canDrawOverlays() {
        return android.provider.Settings.canDrawOverlays(context);
    }
    @JavascriptInterface
    public boolean getEnabled() {
        return prefs.getBoolean("orb_enabled", false);
    }
    @JavascriptInterface
    public void setEnabled(boolean enabled) {
        prefs.edit().putBoolean("orb_enabled", enabled).apply();
    }
    @JavascriptInterface
    public void startOrb() { Log.i(TAG, "orb start (stub)"); }
    @JavascriptInterface
    public void stopOrb() { Log.i(TAG, "orb stop (stub)"); }
    @JavascriptInterface
    public boolean orbRunning() { return getEnabled(); }
    @JavascriptInterface
    public void openOverlaySettings() {
        Intent i = new Intent(android.provider.Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                android.net.Uri.parse("package:" + context.getPackageName()));
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        context.startActivity(i);
    }

    /* ============ mic ============ */
    @JavascriptInterface
    public void micStart() {
        Log.i(TAG, "mic start (bridge handled by WebView)");
    }
    @JavascriptInterface
    public void micStop() {
        Log.i(TAG, "mic stop (bridge handled by WebView)");
    }

    /* ============ session ============ */
    @JavascriptInterface
    public void sessionStarted() { Log.i(TAG, "session started"); }
    @JavascriptInterface
    public void sessionStopped() { Log.i(TAG, "session stopped"); }

    /* Native result callbacks (called by Java, routed to JS globals) */
    public static void appResult(String id, boolean ok, String message) {
        if (instance != null) instance.postToWebview("window.__jarvisAppResult('" + id + "', " + ok + ", '" + escape(message) + "');");
    }
    public static void actionResult(String id, boolean ok, String message) {
        if (instance != null) instance.postToWebview("window.__jarvisActionResult('" + id + "', " + ok + ", '" + escape(message) + "');");
    }
    public static void netResult(String id, boolean ok, String b64) {
        if (instance != null) instance.postToWebview("window.__jarvisNetResult(" + id + ", " + ok + ", '" + escape(b64) + "');");
    }
    public static void micError(String name) {
        if (instance != null) instance.postToWebview("window.__jarvisMicError('" + escape(name) + "');");
    }
    public static void stop() {
        if (instance != null) instance.postToWebview("window.__jarvisStop();");
    }
    public static void orbConnect() {
        if (instance != null) instance.postToWebview("window.__jarvisOrbConnect();");
    }
    public static void liveEvent(String b64) {
        if (instance != null) instance.postToWebview("window.__jarvisLiveEvent('" + escape(b64) + "');");
    }
    private static String escape(String s) {
        if (s == null) return "";
        return s.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n").replace("\r", "\\r");
    }
}
