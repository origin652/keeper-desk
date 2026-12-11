"""Install native Android Capacitor plugins (ModuleDownloadPlugin) into `mobile-android/android/`.

Run after `npx cap add android` so Android APK gets an in-app WebView download popup
that intercepts downloads, auto-closes when finished, and streams the file back to JS
for E2EE Relay upload — matching the Windows/macOS Tauri desktop experience.
"""

from __future__ import annotations

from pathlib import Path

MAIN_ACTIVITY_JAVA = """package com.keeperdesk.mobile;

import android.os.Bundle;
import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {
    @Override
    public void onCreate(Bundle savedInstanceState) {
        registerPlugin(ModuleDownloadPlugin.class);
        super.onCreate(savedInstanceState);
    }
}
"""

MODULE_DOWNLOAD_PLUGIN_JAVA = r"""package com.keeperdesk.mobile;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.Dialog;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.ViewGroup;
import android.view.Window;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.URLUtil;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.RandomAccessFile;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLDecoder;
import java.util.Locale;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

@CapacitorPlugin(name = "ModuleDownload")
public class ModuleDownloadPlugin extends Plugin {
    private Dialog activeDialog;
    private WebView activeWebView;
    private TextView statusTextView;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final ExecutorService downloadExecutor = Executors.newSingleThreadExecutor();
    private volatile boolean downloadInFlight = false;

    @SuppressLint("SetJavaScriptEnabled")
    @PluginMethod
    public void openModuleDownloadWindow(PluginCall call) {
        final String targetUrl = call.getString("url", "");
        final String title = call.getString("title", "下载模组");
        final String campaignId = call.getString("campaignId", "");
        if (targetUrl == null || targetUrl.trim().isEmpty()) {
            call.reject("Missing download url");
            return;
        }
        final Activity activity = getActivity();
        if (activity == null || activity.isFinishing()) {
            call.reject("Activity unavailable");
            return;
        }

        mainHandler.post(() -> {
            dismissDialogInternal();
            downloadInFlight = false;

            Dialog dialog = new Dialog(activity, android.R.style.Theme_Black_NoTitleBar_Fullscreen);
            dialog.requestWindowFeature(Window.FEATURE_NO_TITLE);
            dialog.setCancelable(true);

            LinearLayout root = new LinearLayout(activity);
            root.setOrientation(LinearLayout.VERTICAL);
            root.setBackgroundColor(Color.parseColor("#18191b"));
            root.setLayoutParams(new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            ));

            // Top bar with title + close button
            LinearLayout topBar = new LinearLayout(activity);
            topBar.setOrientation(LinearLayout.HORIZONTAL);
            topBar.setGravity(Gravity.CENTER_VERTICAL);
            topBar.setBackgroundColor(Color.parseColor("#1f2126"));
            int padH = dp(activity, 12);
            int padV = dp(activity, 10);
            topBar.setPadding(padH, padV, padH, padV);

            LinearLayout titleCol = new LinearLayout(activity);
            titleCol.setOrientation(LinearLayout.VERTICAL);
            LinearLayout.LayoutParams titleLp = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.0f
            );
            titleCol.setLayoutParams(titleLp);

            TextView titleTv = new TextView(activity);
            titleTv.setText(title != null && !title.trim().isEmpty() ? title.trim() : "模组下载");
            titleTv.setTextColor(Color.parseColor("#f3f4f6"));
            titleTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
            titleTv.setTypeface(Typeface.DEFAULT_BOLD);
            titleTv.setSingleLine(true);

            TextView subTv = new TextView(activity);
            subTv.setText("点击页面中的下载按钮，完成后将自动关闭弹窗并回传");
            subTv.setTextColor(Color.parseColor("#9ca3af"));
            subTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f);
            subTv.setSingleLine(true);
            statusTextView = subTv;

            titleCol.addView(titleTv);
            titleCol.addView(subTv);

            Button closeBtn = new Button(activity);
            closeBtn.setText("关闭");
            closeBtn.setTextColor(Color.parseColor("#f3f4f6"));
            closeBtn.setBackgroundColor(Color.parseColor("#374151"));
            closeBtn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
            closeBtn.setPadding(dp(activity, 12), dp(activity, 4), dp(activity, 12), dp(activity, 4));
            closeBtn.setOnClickListener(v -> dismissDialogInternal());

            topBar.addView(titleCol);
            topBar.addView(closeBtn);
            root.addView(topBar, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ));

            WebView webView = new WebView(activity);
            WebSettings ws = webView.getSettings();
            ws.setJavaScriptEnabled(true);
            ws.setDomStorageEnabled(true);
            ws.setDatabaseEnabled(true);
            ws.setAllowFileAccess(false);
            ws.setLoadWithOverviewMode(true);
            ws.setUseWideViewPort(true);
            ws.setBuiltInZoomControls(true);
            ws.setDisplayZoomControls(false);
            ws.setSupportMultipleWindows(false);
            ws.setMixedContentMode(WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE);

            CookieManager cm = CookieManager.getInstance();
            cm.setAcceptCookie(true);
            cm.setAcceptThirdPartyCookies(webView, true);

            webView.setWebChromeClient(new WebChromeClient());
            webView.setWebViewClient(new WebViewClient() {
                @Override
                public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                    Uri u = request != null ? request.getUrl() : null;
                    if (u == null) return false;
                    String scheme = u.getScheme() != null ? u.getScheme().toLowerCase(Locale.ROOT) : "";
                    if ("http".equals(scheme) || "https".equals(scheme)) {
                        return false; // Keep navigation inside the in-app popup
                    }
                    return true;
                }
            });

            webView.setDownloadListener(new DownloadListener() {
                @Override
                public void onDownloadStart(
                    String dlUrl,
                    String userAgent,
                    String contentDisposition,
                    String mimeType,
                    long contentLength
                ) {
                    if (downloadInFlight) return;
                    downloadInFlight = true;
                    final String pageReferer = webView.getUrl() != null ? webView.getUrl() : targetUrl;
                    final String cookies = CookieManager.getInstance().getCookie(dlUrl);
                    final String refCookies = CookieManager.getInstance().getCookie(pageReferer);
                    final String mergedCookies = mergeCookies(cookies, refCookies);

                    updateStatus("已拦截下载，正在下载模组文件…");
                    downloadExecutor.execute(() -> performDownload(
                        activity,
                        campaignId,
                        dlUrl,
                        pageReferer,
                        userAgent,
                        mergedCookies,
                        contentDisposition,
                        mimeType
                    ));
                }
            });

            root.addView(webView, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                0,
                1.0f
            ));

            dialog.setContentView(root);
            dialog.setOnDismissListener(d -> {
                if (activeWebView != null) {
                    try {
                        activeWebView.stopLoading();
                        activeWebView.destroy();
                    } catch (Throwable ignored) {}
                    activeWebView = null;
                }
                activeDialog = null;
                statusTextView = null;
            });

            activeDialog = dialog;
            activeWebView = webView;
            dialog.show();
            webView.loadUrl(targetUrl);
            call.resolve();
        });
    }

    @PluginMethod
    public void closeModuleDownloadWindow(PluginCall call) {
        mainHandler.post(() -> {
            dismissDialogInternal();
            call.resolve();
        });
    }

    @PluginMethod
    public void readDownloadChunk(PluginCall call) {
        final String path = call.getString("path", "");
        final int offset = call.getInt("offset", 0);
        final int length = call.getInt("length", 1048576);
        if (path == null || path.isEmpty()) {
            call.reject("Missing path");
            return;
        }
        try {
            File cacheDir = getContext().getCacheDir().getCanonicalFile();
            File target = new File(path).getCanonicalFile();
            if (!target.getPath().startsWith(cacheDir.getPath()) || !target.exists()) {
                call.reject("Invalid cache download file");
                return;
            }
            long total = target.length();
            if (offset < 0 || offset >= total) {
                JSObject res = new JSObject();
                res.put("base64", "");
                res.put("bytesRead", 0);
                res.put("totalSize", total);
                res.put("eof", true);
                call.resolve(res);
                return;
            }
            int toRead = (int) Math.min(Math.max(1024, Math.min(length, 2 * 1024 * 1024)), total - offset);
            byte[] buf = new byte[toRead];
            int n;
            try (RandomAccessFile raf = new RandomAccessFile(target, "r")) {
                raf.seek(offset);
                n = raf.read(buf);
            }
            if (n <= 0) n = 0;
            String b64 = Base64.encodeToString(buf, 0, n, Base64.NO_WRAP);
            JSObject res = new JSObject();
            res.put("base64", b64);
            res.put("bytesRead", n);
            res.put("totalSize", total);
            res.put("eof", (offset + n) >= total);
            call.resolve(res);
        } catch (Exception e) {
            call.reject("Read chunk failed: " + e.getMessage());
        }
    }

    @PluginMethod
    public void cleanupDownload(PluginCall call) {
        final String path = call.getString("path", "");
        if (path != null && !path.isEmpty()) {
            try {
                File cacheDir = getContext().getCacheDir().getCanonicalFile();
                File target = new File(path).getCanonicalFile();
                if (target.getPath().startsWith(cacheDir.getPath()) && target.exists()) {
                    target.delete();
                }
            } catch (Throwable ignored) {}
        }
        call.resolve();
    }

    private void performDownload(
        Activity activity,
        String campaignId,
        String dlUrl,
        String referer,
        String userAgent,
        String cookies,
        String contentDisposition,
        String mimeType
    ) {
        HttpURLConnection conn = null;
        File outFile = null;
        try {
            String currentUrl = dlUrl;
            String finalDisp = contentDisposition;
            String finalMime = mimeType;
            int redirects = 0;
            while (redirects < 10) {
                URL u = new URL(currentUrl);
                conn = (HttpURLConnection) u.openConnection();
                conn.setInstanceFollowRedirects(false);
                conn.setConnectTimeout(25000);
                conn.setReadTimeout(60000);
                if (userAgent != null && !userAgent.isEmpty()) {
                    conn.setRequestProperty("User-Agent", userAgent);
                }
                if (referer != null && !referer.isEmpty()) {
                    conn.setRequestProperty("Referer", referer);
                }
                String urlCookies = CookieManager.getInstance().getCookie(currentUrl);
                String sendCookies = mergeCookies(urlCookies, cookies);
                if (sendCookies != null && !sendCookies.isEmpty()) {
                    conn.setRequestProperty("Cookie", sendCookies);
                }

                int code = conn.getResponseCode();
                if (code == 301 || code == 302 || code == 303 || code == 307 || code == 308) {
                    String loc = conn.getHeaderField("Location");
                    conn.disconnect();
                    if (loc == null || loc.isEmpty()) break;
                    currentUrl = new URL(u, loc).toString();
                    redirects++;
                    continue;
                }
                if (code < 200 || code >= 300) {
                    throw new RuntimeException("下载失败（HTTP " + code + "）");
                }
                String hdrDisp = conn.getHeaderField("Content-Disposition");
                if (hdrDisp != null && !hdrDisp.isEmpty()) {
                    finalDisp = hdrDisp;
                }
                String hdrMime = conn.getContentType();
                if (hdrMime != null && !hdrMime.isEmpty()) {
                    finalMime = hdrMime;
                }
                break;
            }
            if (conn == null) {
                throw new RuntimeException("无法建立下载连接");
            }

            String fileName = extractFileName(currentUrl, finalDisp, finalMime);
            File dlDir = new File(activity.getCacheDir(), "module_downloads");
            if (!dlDir.exists()) dlDir.mkdirs();
            outFile = new File(dlDir, UUID.randomUUID().toString().substring(0, 8) + "_" + sanitizeFileName(fileName));

            long totalRead = 0;
            long lastNotify = 0;
            byte[] buf = new byte[32768];
            try (InputStream in = conn.getInputStream(); FileOutputStream fos = new FileOutputStream(outFile)) {
                int n;
                while ((n = in.read(buf)) != -1) {
                    fos.write(buf, 0, n);
                    totalRead += n;
                    long now = System.currentTimeMillis();
                    if (now - lastNotify > 250) {
                        lastNotify = now;
                        final String mb = String.format(Locale.US, "%.1f MB", totalRead / (1024.0 * 1024.0));
                        updateStatus("正在下载《" + fileName + "》… (" + mb + ")");
                    }
                }
                fos.flush();
            }

            if (totalRead <= 0) {
                throw new RuntimeException("下载文件为空");
            }

            final String savedPath = outFile.getAbsolutePath();
            final long savedSize = totalRead;
            final String savedName = fileName;

            mainHandler.post(() -> {
                downloadInFlight = false;
                dismissDialogInternal();
                JSObject payload = new JSObject();
                payload.put("campaignId", campaignId);
                payload.put("path", savedPath);
                payload.put("fileName", savedName);
                payload.put("size", savedSize);
                notifyListeners("moduleDownloadFinished", payload);
            });
        } catch (Exception e) {
            if (outFile != null && outFile.exists()) {
                outFile.delete();
            }
            final String errMsg = e.getMessage() != null ? e.getMessage() : "下载失败";
            mainHandler.post(() -> {
                downloadInFlight = false;
                updateStatus("下载出错：" + errMsg);
                JSObject payload = new JSObject();
                payload.put("campaignId", campaignId);
                payload.put("error", errMsg);
                notifyListeners("moduleDownloadError", payload);
            });
        } finally {
            if (conn != null) {
                try {
                    conn.disconnect();
                } catch (Throwable ignored) {}
            }
        }
    }

    private void dismissDialogInternal() {
        if (activeDialog != null) {
            try {
                if (activeDialog.isShowing()) {
                    activeDialog.dismiss();
                }
            } catch (Throwable ignored) {}
            activeDialog = null;
        }
    }

    private void updateStatus(String text) {
        mainHandler.post(() -> {
            if (statusTextView != null) {
                statusTextView.setText(text);
            }
        });
    }

    private static int dp(Activity activity, int value) {
        return Math.round(TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP, value, activity.getResources().getDisplayMetrics()
        ));
    }

    private static String mergeCookies(String a, String b) {
        if (a == null || a.isEmpty()) return b != null ? b : "";
        if (b == null || b.isEmpty() || a.equals(b)) return a;
        return a + "; " + b;
    }

    private static String extractFileName(String url, String contentDisposition, String mimeType) {
        if (contentDisposition != null && !contentDisposition.isEmpty()) {
            // RFC 5987 filename*=UTF-8''...
            Matcher mStar = Pattern.compile("filename\\*=UTF-8''([^;]+)", Pattern.CASE_INSENSITIVE)
                .matcher(contentDisposition);
            if (mStar.find()) {
                try {
                    String decoded = URLDecoder.decode(mStar.group(1).trim(), "UTF-8");
                    if (!decoded.isEmpty()) return decoded;
                } catch (Exception ignored) {}
            }
            Matcher mPlain = Pattern.compile("filename=\"?([^\";]+)\"?", Pattern.CASE_INSENSITIVE)
                .matcher(contentDisposition);
            if (mPlain.find()) {
                String raw = mPlain.group(1).trim();
                try {
                    raw = URLDecoder.decode(raw, "UTF-8");
                } catch (Exception ignored) {}
                if (!raw.isEmpty()) return raw;
            }
        }
        String guessed = URLUtil.guessFileName(url, contentDisposition, mimeType);
        return (guessed != null && !guessed.isEmpty()) ? guessed : "module.zip";
    }

    private static String sanitizeFileName(String name) {
        String clean = name.replaceAll("[\\\\/:*?\"<>|\\r\\n]", "_").trim();
        return clean.isEmpty() ? "module.zip" : clean;
    }
}
"""


def main() -> None:
    base_dir = Path(__file__).resolve().parent.parent
    pkg_dir = base_dir / "android" / "app" / "src" / "main" / "java" / "com" / "keeperdesk" / "mobile"
    if not pkg_dir.is_dir():
        print(f"[android-plugins] Skip: {pkg_dir} not found yet (run `npx cap add android` first)")
        return

    (pkg_dir / "MainActivity.java").write_text(MAIN_ACTIVITY_JAVA, encoding="utf-8")
    (pkg_dir / "ModuleDownloadPlugin.java").write_text(MODULE_DOWNLOAD_PLUGIN_JAVA, encoding="utf-8")
    print(f"[android-plugins] Installed MainActivity.java & ModuleDownloadPlugin.java into {pkg_dir}")


if __name__ == "__main__":
    main()
