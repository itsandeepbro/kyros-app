package com.sandeep.kyros;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.content.Intent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.graphics.Path;
import android.os.Bundle;
import android.util.Log;

import java.util.ArrayList;

/**
 * KyrosAccessibilityService
 * -------------------------
 * Full Power bridge: read the screen, tap, swipe, type, open apps.
 * Results are sent back to the WebView via KyrosBridge.postToWebview().
 */
public class KyrosAccessibilityService extends AccessibilityService {

    private static final String TAG = "KyrosAccessibility";

    public static String lastScreenText = "";
    public static boolean bound = false;
    private static KyrosAccessibilityService instance;

    public static boolean typeText(String text) {
        if (instance != null) return instance.doTypeText(text);
        return false;
    }

    public static boolean pressKey(String key) {
        if (instance != null) return instance.doPressKey(key);
        return false;
    }

    public static String readScreen() {
        if (instance != null) return instance.doReadScreen();
        return "";
    }

    /* ---------- click ---------- */
    public static boolean click(String label, float x, float y) {
        if (instance != null) return instance.tap(label, x, y);
        return false;
    }

    /* ---------- scroll ---------- */
    public static boolean scroll(String direction) {
        if (instance != null) return instance.swipe(direction);
        return false;
    }

    /* ---------- wake word callback ---------- */
    public static KyrosWakeWordService.WakeWordCallback getWakeWordCallback() {
        return KyrosWakeWordService.onWakeWord;
    }

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        instance = this;
        bound = true;
        Log.i(TAG, "Kyros Full Power bound");
    }

    @Override
    public boolean onUnbind(Intent intent) {
        instance = null;
        bound = false;
        return super.onUnbind(intent);
    }

    @Override
    public void onAccessibilityEvent(android.view.accessibility.AccessibilityEvent event) {
        // no-op - we poll on demand via readScreen()
    }

    @Override
    public void onInterrupt() {
        // no-op
    }

    /* ---------- read screen ---------- */
    public String doReadScreen() {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) {
            lastScreenText = "";
            return "";
        }
        StringBuilder sb = new StringBuilder();
        collect(root, sb, 0);
        lastScreenText = sb.toString().trim();
        root.recycle();
        return lastScreenText;
    }

    private void collect(AccessibilityNodeInfo node, StringBuilder sb, int depth) {
        if (node == null) return;
        String text = node.getText() != null ? node.getText().toString() : "";
        String desc = node.getContentDescription() != null ? node.getContentDescription().toString() : "";
        String cls = node.getClassName() != null ? node.getClassName().toString() : "";
        boolean clickable = node.isClickable();
        boolean focusable = node.isFocusable();

        boolean isLabel = !text.isEmpty() && (clickable || focusable || depth <= 2);
        if (!text.isEmpty()) {
            sb.append(text);
            if (clickable) sb.append(" [tap]");
            sb.append("\n");
        } else if (!desc.isEmpty()) {
            sb.append(desc);
            if (clickable) sb.append(" [tap]");
            sb.append("\n");
        }

        for (int i = 0; i < node.getChildCount(); i++) {
            AccessibilityNodeInfo child = node.getChild(i);
            if (child != null) {
                collect(child, sb, depth + 1);
                child.recycle();
            }
        }
    }

    /* ---------- tap ---------- */
    public boolean tap(String label, float x, float y) {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) return false;

        AccessibilityNodeInfo target = null;
        if (label != null && !label.isEmpty()) {
            target = findByText(root, label);
        }
        if (target == null && x >= 0 && y >= 0) {
            target = findByPoint(root, x, y);
        }
        if (target == null) {
            root.recycle();
            return false;
        }
        boolean ok = target.performAction(AccessibilityNodeInfo.ACTION_CLICK);
        if (!ok) ok = target.performAction(AccessibilityNodeInfo.ACTION_FOCUS);
        root.recycle();
        return ok;
    }

    private AccessibilityNodeInfo findByText(AccessibilityNodeInfo node, String label) {
        if (node == null) return null;
        String text = node.getText() != null ? node.getText().toString() : "";
        String desc = node.getContentDescription() != null ? node.getContentDescription().toString() : "";
        if ((text != null && text.equalsIgnoreCase(label)) ||
            (desc != null && desc.equalsIgnoreCase(label))) {
            return node;
        }
        for (int i = 0; i < node.getChildCount(); i++) {
            AccessibilityNodeInfo child = node.getChild(i);
            if (child != null) {
                AccessibilityNodeInfo found = findByText(child, label);
                if (found != null) return found;
                child.recycle();
            }
        }
        return null;
    }

    private AccessibilityNodeInfo findByPoint(AccessibilityNodeInfo node, float x, float y) {
        // x, y are percentages 0-100 of the screen bounds
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) return null;
        android.graphics.Rect bounds = new android.graphics.Rect();
        root.getBoundsInScreen(bounds);
        int px = bounds.left + Math.round(bounds.width() * x / 100f);
        int py = bounds.top + Math.round(bounds.height() * y / 100f);
        AccessibilityNodeInfo found = findPoint(root, px, py);
        return found;
    }

    private AccessibilityNodeInfo findPoint(AccessibilityNodeInfo node, int px, int py) {
        if (node == null) return null;
        android.graphics.Rect bounds = new android.graphics.Rect();
        node.getBoundsInScreen(bounds);
        if (bounds.contains(px, py) && node.isClickable()) return node;
        for (int i = 0; i < node.getChildCount(); i++) {
            AccessibilityNodeInfo child = node.getChild(i);
            if (child != null) {
                AccessibilityNodeInfo found = findPoint(child, px, py);
                if (found != null) return found;
                child.recycle();
            }
        }
        return null;
    }

    /* ---------- swipe ---------- */
    public boolean swipe(String direction) {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) return false;
        android.graphics.Rect bounds = new android.graphics.Rect();
        root.getBoundsInScreen(bounds);
        int cx = bounds.centerX();
        int cy = bounds.centerY();
        int w = bounds.width();
        int h = bounds.height();
        Path path = new Path();
        path.moveTo(cx, cy);
        switch (direction) {
            case "up": path.lineTo(cx, cy - h / 3); break;
            case "down": path.lineTo(cx, cy + h / 3); break;
            case "left": path.lineTo(cx - w / 3, cy); break;
            case "right": path.lineTo(cx + w / 3, cy); break;
            default: root.recycle(); return false;
        }
        GestureDescription.Builder gb = new GestureDescription.Builder();
        gb.addStroke(new GestureDescription.StrokeDescription(path, 0, 300));
        boolean ok = dispatchGesture(gb.build(), null, null);
        root.recycle();
        return ok;
    }

    /* ---------- type ---------- */
    public boolean doTypeText(String text) {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) return false;
        AccessibilityNodeInfo source = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        if (source == null) {
            root.recycle();
            return false;
        }
        Bundle args = new Bundle();
        args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text);
        boolean ok = source.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args);
        source.recycle();
        root.recycle();
        return ok;
    }

    /* ---------- press key ---------- */
    public boolean doPressKey(String key) {
        switch (key) {
            case "back": return performGlobalAction(GLOBAL_ACTION_BACK);
            case "home": return performGlobalAction(GLOBAL_ACTION_HOME);
            case "recents": return performGlobalAction(GLOBAL_ACTION_RECENTS);
            case "notifications": return performGlobalAction(GLOBAL_ACTION_NOTIFICATIONS);
            case "lock": return performGlobalAction(GLOBAL_ACTION_LOCK_SCREEN);
            default: return false;
        }
    }
}
