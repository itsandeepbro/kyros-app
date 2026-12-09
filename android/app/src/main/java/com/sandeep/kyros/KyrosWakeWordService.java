package com.sandeep.kyros;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;
import android.os.Bundle;
import android.os.IBinder;
import android.os.PowerManager;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.util.Log;

import androidx.core.app.NotificationCompat;

import java.util.ArrayList;
import java.util.Locale;

/**
 * KyrosWakeWordService
 * ---------------------
 * Foreground service that keeps a SpeechRecognizer listening for the wake
 * word "Kyros" or "Hey Kyros" even while the app is minimized. When heard,
 * it injects window.onKyrosWakeWord() into the Capacitor WebView via KyrosJsApi.
 */
public class KyrosWakeWordService extends Service implements RecognitionListener {

    private static final String TAG = "KyrosWakeWord";
    private static final int NOTIF_ID = 1001;
    private static final String CHANNEL_ID = "com.sandeep.kyros.wake_word";

    private SpeechRecognizer recognizer;
    private Intent recognizerIntent;
    private boolean listening = false;
    private boolean enabled = true;

    private PowerManager.WakeLock wakeLock;

    private static KyrosWakeWordService instance;

    public interface WakeWordCallback {
        void onWakeWord(String phrase);
    }
    public static WakeWordCallback onWakeWord;

    public static KyrosWakeWordService getInstance() { return instance; }
    public boolean isEnabled() { return enabled; }
    public void setEnabled(boolean e) { this.enabled = e; if (!e && recognizer != null) stopListening(); }

    @Override
    public void onCreate() {
        super.onCreate();
        instance = this;
        SharedPreferences sp = getSharedPreferences("kyros_prefs", MODE_PRIVATE);
        enabled = sp.getBoolean("wake_word_enabled", true);
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIF_ID, makeNotification(),
                    android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
        } else {
            startForeground(NOTIF_ID, makeNotification());
        }
        acquireWakeLock();
        if (enabled) startListening();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && "com.sandeep.kyros.TOGGLE_WAKE".equals(intent.getAction())) {
            boolean en = intent.getBooleanExtra("enabled", true);
            setEnabled(en);
            if (en) startListening();
        }
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        stopListening();
        releaseWakeLock();
        instance = null;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }

    /* ---------- notification / foreground ---------- */
    private Notification makeNotification() {
        createChannel();
        Intent open = new Intent(this, com.getcapacitor.BridgeActivity.class);
        open.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent pi = PendingIntent.getActivity(this, 0, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        return new NotificationCompat.Builder(this, CHANNEL_ID)
                .setContentTitle(getString(R.string.wake_word_service))
                .setContentText(enabled ? getString(R.string.wake_word_description) : "Wake word listening off")
                .setSmallIcon(android.R.drawable.ic_dialog_info)
                .setOngoing(true)
                .setContentIntent(pi)
                .build();
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel ch = new NotificationChannel(CHANNEL_ID, getString(R.string.channel_ww_name), NotificationManager.IMPORTANCE_LOW);
            ch.setDescription(getString(R.string.wake_word_description));
            ch.setSound(null, null);
            ch.enableLights(false);
            ch.enableVibration(false);
            NotificationManager nm = getSystemService(NotificationManager.class);
            if (nm != null) nm.createNotificationChannel(ch);
        }
    }

    private void updateNotification() {
        try {
            if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIF_ID, makeNotification(),
                    android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
        } else {
            startForeground(NOTIF_ID, makeNotification());
        }
        } catch (Exception e) { Log.w(TAG, "notif update", e); }
    }

    /* ---------- wake lock ---------- */
    private void acquireWakeLock() {
        if (wakeLock == null) {
            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "KyrosWakeWord:WakeLock");
            wakeLock.acquire(10 * 60 * 1000);
        }
    }
    private void releaseWakeLock() {
        if (wakeLock != null) { try { wakeLock.release(); } catch (Exception ignored) {} wakeLock = null; }
    }

    /* ---------- listening loop ---------- */
    private void startListening() {
        if (!enabled) return;
        if (recognizer != null) return;
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            Log.w(TAG, "SpeechRecognizer not available");
            return;
        }
        recognizer = SpeechRecognizer.createSpeechRecognizer(this);
        recognizer.setRecognitionListener(this);
        recognizerIntent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
        recognizerIntent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-IN");
        recognizerIntent.putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true);
        recognizerIntent.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 5);
        listening = true;
        recognizer.startListening(recognizerIntent);
        Log.d(TAG, "wake-word listening started");
    }

    private void stopListening() {
        listening = false;
        if (recognizer != null) {
            try { recognizer.stopListening(); recognizer.cancel(); recognizer.destroy(); } catch (Exception ignored) {}
            recognizer = null;
        }
    }

    private void restartListening() {
        stopListening();
        try { Thread.sleep(800); } catch (InterruptedException ignored) {}
        if (enabled) startListening();
    }

    /* ---------- chime (vibration only) ---------- */
    private void playChime() {
        try {
            Vibrator v = (Vibrator) getSystemService(Context.VIBRATOR_SERVICE);
            if (v != null && v.hasVibrator()) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) v.vibrate(VibrationEffect.createOneShot(60, VibrationEffect.DEFAULT_AMPLITUDE));
                else v.vibrate(60);
            }
        } catch (Exception ignored) {}
    }

    /* ---------- RecognitionListener ---------- */
    @Override
    public void onReadyForSpeech(Bundle params) { /* no-op */ }
    @Override
    public void onBeginningOfSpeech() { /* no-op */ }
    @Override
    public void onRmsChanged(float rmsdB) { /* no-op */ }
    @Override
    public void onBufferReceived(byte[] buffer) { /* no-op */ }
    @Override
    public void onEndOfSpeech() { restartListening(); }
    @Override
    public void onError(int error) {
        Log.w(TAG, "recognizer error: " + error);
        restartListening();
    }

    @Override
    public void onResults(Bundle results) {
        if (!enabled) return;
        ArrayList<String> matches = results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
        if (matches == null) return;
        for (String m : matches) {
            String norm = m.trim().toLowerCase(Locale.ROOT).replaceAll("[,.!?;:\"()]+", " ");
            if (norm.contains("kyros") || norm.contains("hey kyros") || norm.contains("arise")) {
                Log.d(TAG, "WAKE WORD heard: " + m);
                playChime();
                fireWakeWord(m);
                return;
            }
        }
    }

    @Override
    public void onPartialResults(Bundle partialResults) {
        if (!enabled) return;
        ArrayList<String> matches = partialResults.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
        if (matches == null) return;
        for (String m : matches) {
            String norm = m.trim().toLowerCase(Locale.ROOT).replaceAll("[,.!?;:\"()]+", " ");
            if (norm.contains("kyros") || norm.contains("hey kyros") || norm.contains("arise")) {
                Log.d(TAG, "WAKE WORD (partial) heard: " + m);
                playChime();
                fireWakeWord(m);
                return;
            }
        }
    }

    @Override
    public void onEvent(int eventType, Bundle params) { /* no-op */ }

    /* ---------- inject into WebView ---------- */
    private void fireWakeWord(String phrase) {
        if (onWakeWord != null) {
            onWakeWord.onWakeWord(phrase);
        } else {
            injectWakeWord(phrase);
        }
    }

    private void injectWakeWord(String phrase) {
        KyrosJsApi api = KyrosJsApi.getInstance();
        if (api != null) {
            String safe = phrase == null ? "" : phrase.toLowerCase(Locale.ROOT)
                    .replace("\\", " ").replace("'", " ").replace("\n", " ").replace("\r", " ");
            api.postToWebview("window.onKyrosWakeWord && window.onKyrosWakeWord('" + safe + "');");
        } else {
            Log.w(TAG, "KyrosJsApi not ready - wake word drop deferred");
        }
    }
}
