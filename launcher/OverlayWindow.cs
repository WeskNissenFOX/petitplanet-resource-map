using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace ResourceMapLauncher
{
    public sealed class OverlayWindow : Form
    {
        [StructLayout(LayoutKind.Sequential)]
        private struct MARGINS
        {
            public int Left, Right, Top, Bottom;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct RECT
        {
            public int Left, Top, Right, Bottom;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct POINT
        {
            public int X, Y;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct MINMAXINFO
        {
            public POINT ptReserved;
            public POINT ptMaxSize;
            public POINT ptMaxPosition;
            public POINT ptMinTrackSize;
            public POINT ptMaxTrackSize;
        }

        [DllImport("dwmapi.dll")]
        private static extern int DwmExtendFrameIntoClientArea(IntPtr hWnd, ref MARGINS pMarInset);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern int GetWindowLong(IntPtr hWnd, int nIndex);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern int SetWindowLong(IntPtr hWnd, int nIndex, int dwNewLong);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool SetLayeredWindowAttributes(IntPtr hwnd, uint crKey, byte bAlpha, uint dwFlags);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);

        [DllImport("user32.dll")]
        private static extern bool ReleaseCapture();

        [DllImport("user32.dll", CharSet = CharSet.Auto)]
        private static extern IntPtr SendMessage(IntPtr hWnd, int Msg, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr FindWindow(string? lpClassName, string lpWindowName);

        [DllImport("user32.dll")]
        private static extern bool IsWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern bool IsWindowVisible(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern bool IsIconic(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern bool GetClientRect(IntPtr hWnd, out RECT lpRect);

        [DllImport("user32.dll")]
        private static extern bool ClientToScreen(IntPtr hWnd, ref POINT lpPoint);

        [DllImport("user32.dll")]
        private static extern IntPtr GetForegroundWindow();

        [DllImport("user32.dll")]
        private static extern bool SetForegroundWindow(IntPtr hWnd);

        private const int GWL_EXSTYLE = -20;
        private const int WS_EX_TRANSPARENT = 0x00000020;
        private const int WS_EX_TOOLWINDOW = 0x00000080;
        private const int WS_EX_TOPMOST = 0x00000008;
        private const int WS_EX_LAYERED = 0x00080000;
        private const int WS_EX_NOACTIVATE = 0x08000000;
        private const uint LWA_ALPHA = 0x00000002;

        private static readonly IntPtr HWND_TOPMOST = new IntPtr(-1);
        private const uint SWP_NOSIZE = 0x0001;
        private const uint SWP_NOMOVE = 0x0002;
        private const uint SWP_NOACTIVATE = 0x0010;
        private const uint SWP_FRAMECHANGED = 0x0020;

        private const int WM_MOUSEACTIVATE = 0x0021;
        private const int MA_NOACTIVATE = 3;
        private const int WM_GETMINMAXINFO = 0x0024;
        private const int WM_NCLBUTTONDOWN = 0x00A1;
        private const int WM_EXITSIZEMOVE = 0x0232;

        private const int HTCAPTION = 2;
        private const int HTLEFT = 10;
        private const int HTRIGHT = 11;
        private const int HTTOP = 12;
        private const int HTTOPLEFT = 13;
        private const int HTTOPRIGHT = 14;
        private const int HTBOTTOM = 15;
        private const int HTBOTTOMLEFT = 16;
        private const int HTBOTTOMRIGHT = 17;

        private readonly string _root;
        private readonly string _baseUrl;
        private readonly Action<string> _log;
        private readonly HttpClient _http;
        private readonly WebView2 _webView;
        private readonly Timer _trackTimer;

        private bool _initialized;
        private bool _initializing;
        private bool _forceClosing;
        private bool _clickThrough;
        private string _mode = "fullscreen";
        private string _style = "island";
        private Rectangle _minimapBounds = Rectangle.Empty;
        private Rectangle _lastFullscreenRect = Rectangle.Empty;
        private HotkeySettings _hotkeys = new HotkeySettings();

        public event Action? StateChanged;

        public bool IsOverlayVisible => Visible;
        public bool IsClickThrough => _clickThrough;
        public string Mode => _mode;
        public string VisualStyle => _style;

        public OverlayWindow(string root, string baseUrl, HotkeySettings hotkeys, Action<string> log)
        {
            _root = root;
            _baseUrl = baseUrl.TrimEnd('/');
            _hotkeys = hotkeys ?? new HotkeySettings();
            _log = log;
            _http = new HttpClient(new HttpClientHandler { UseProxy = false }) { Timeout = TimeSpan.FromSeconds(3) };

            Text = "星布谷地 · 地图遮罩层";
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            ShowInTaskbar = false;
            TopMost = true;
            BackColor = Color.Black;
            DoubleBuffered = false;

            LoadSavedGeometry();

            _webView = new WebView2
            {
                Dock = DockStyle.Fill,
                DefaultBackgroundColor = Color.Transparent
            };
            Controls.Add(_webView);

            _trackTimer = new Timer { Interval = 500 };
            _trackTimer.Tick += (_, __) => TrackGameAndKeepTopMost();
        }

        protected override bool ShowWithoutActivation => _clickThrough;

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            ApplyDwmGlass();
            ApplyWindowStyles();
        }

        protected override void OnPaintBackground(PaintEventArgs e)
        {
            e.Graphics.Clear(Color.FromArgb(0, 0, 0, 0));
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (!_forceClosing && e.CloseReason == CloseReason.UserClosing)
            {
                e.Cancel = true;
                HideOverlay();
                return;
            }
            base.OnFormClosing(e);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                try { _trackTimer.Stop(); _trackTimer.Dispose(); } catch { }
                try { _webView.Dispose(); } catch { }
                try { _http.Dispose(); } catch { }
            }
            base.Dispose(disposing);
        }

        protected override void WndProc(ref Message m)
        {
            if (m.Msg == WM_MOUSEACTIVATE && _clickThrough)
            {
                m.Result = (IntPtr)MA_NOACTIVATE;
                return;
            }
            if (m.Msg == WM_GETMINMAXINFO)
            {
                var info = Marshal.PtrToStructure<MINMAXINFO>(m.LParam);
                info.ptMinTrackSize.X = 280;
                info.ptMinTrackSize.Y = 220;
                Marshal.StructureToPtr(info, m.LParam, true);
            }
            base.WndProc(ref m);
            if (m.Msg == WM_EXITSIZEMOVE && _mode == "minimap" && Visible)
            {
                _minimapBounds = Bounds;
                _ = SaveMinimapBoundsAsync(_minimapBounds);
            }
        }

        private void ApplyDwmGlass()
        {
            if (!IsHandleCreated) return;
            try
            {
                var margins = new MARGINS { Left = -1, Right = -1, Top = -1, Bottom = -1 };
                DwmExtendFrameIntoClientArea(Handle, ref margins);
            }
            catch (Exception ex)
            {
                _log("overlay DWM glass failed: " + ex.Message);
            }
        }

        private void ApplyWindowStyles()
        {
            if (!IsHandleCreated) return;
            int ex = GetWindowLong(Handle, GWL_EXSTYLE);
            ex |= WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW;
            if (_clickThrough)
                ex |= WS_EX_TRANSPARENT | WS_EX_NOACTIVATE;
            else
                ex &= ~(WS_EX_TRANSPARENT | WS_EX_NOACTIVATE);

            SetWindowLong(Handle, GWL_EXSTYLE, ex);
            SetLayeredWindowAttributes(Handle, 0, 255, LWA_ALPHA);
            SetWindowPos(Handle, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED);
        }

        public void UpdateHotkeys(HotkeySettings settings)
        {
            _hotkeys = settings ?? new HotkeySettings();
            PushHostStateToPage();
        }

        public async Task ShowOverlayAsync(bool? lockedOverride = null)
        {
            if (lockedOverride.HasValue)
                _clickThrough = lockedOverride.Value;

            ApplyGeometryForCurrentMode(force: true);
            ApplyWindowStyles();

            if (!Visible)
                Show();

            if (!_clickThrough)
            {
                try { Activate(); } catch { }
            }
            else
            {
                SetWindowPos(Handle, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
            }

            _trackTimer.Start();
            StateChanged?.Invoke();

            if (!_initialized && !_initializing)
                await InitializeWebViewAsync();
            else
                PushHostStateToPage();
        }

        public void HideOverlay()
        {
            _trackTimer.Stop();
            if (Visible)
                Hide();
            StateChanged?.Invoke();
        }

        public void ForceClose()
        {
            _forceClosing = true;
            _trackTimer.Stop();
            try { Close(); } catch { }
        }

        public void SetClickThrough(bool locked, bool returnFocusToGame = true)
        {
            _clickThrough = locked;
            ApplyWindowStyles();
            PushHostStateToPage();
            if (!_clickThrough && Visible)
            {
                try { Activate(); } catch { }
            }
            else if (_clickThrough && returnFocusToGame)
            {
                var gameHwnd = FindGameWindow();
                if (gameHwnd != IntPtr.Zero && IsWindowVisible(gameHwnd) && !IsIconic(gameHwnd))
                {
                    try { SetForegroundWindow(gameHwnd); } catch { }
                }
            }
            StateChanged?.Invoke();
        }

        public void SetMode(string mode, bool syncPage = true)
        {
            string next = string.Equals(mode, "minimap", StringComparison.OrdinalIgnoreCase) ? "minimap" : "fullscreen";
            if (_mode == "minimap" && next == "fullscreen" && Visible && Bounds.Width >= 240 && Bounds.Height >= 200)
            {
                _minimapBounds = Bounds;
                _ = SaveMinimapBoundsAsync(_minimapBounds);
            }
            _mode = next;
            ApplyGeometryForCurrentMode(force: true);
            ApplyWindowStyles();
            if (syncPage)
                PushHostStateToPage();
            _ = SavePatchAsync("{\"mode\":\"" + _mode + "\"}");
            StateChanged?.Invoke();
        }

        public void ToggleMode()
        {
            SetMode(_mode == "minimap" ? "fullscreen" : "minimap", syncPage: true);
        }

        public async Task CycleStyleAsync()
        {
            if (!_initialized || _webView.CoreWebView2 == null) return;
            try
            {
                var raw = await _webView.CoreWebView2.ExecuteScriptAsync(
                    "window.__ppOverlay ? window.__ppOverlay.cycleStyle() : ''");
                var trimmed = (raw ?? "").Trim().Trim('"');
                if (trimmed == "island" || trimmed == "full" || trimmed == "markers")
                {
                    _style = trimmed;
                    StateChanged?.Invoke();
                }
            }
            catch (Exception ex)
            {
                _log("overlay cycleStyle failed: " + ex.Message);
            }
        }

        public bool IsGameForeground()
        {
            var gameHwnd = FindGameWindow();
            if (gameHwnd == IntPtr.Zero) return false;
            return GetForegroundWindow() == gameHwnd;
        }

        private async Task InitializeWebViewAsync()
        {
            _initializing = true;
            try
            {
                var userData = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "PetitPlanetResourceMap", "WebView2");
                Directory.CreateDirectory(userData);

                var options = new CoreWebView2EnvironmentOptions("--disable-features=msWebOOUI,msPdfOOUI");
                var env = await CoreWebView2Environment.CreateAsync(null, userData, options);
                await _webView.EnsureCoreWebView2Async(env);

                _webView.DefaultBackgroundColor = Color.Transparent;
                var core = _webView.CoreWebView2;
                core.Settings.AreDefaultContextMenusEnabled = false;
                core.Settings.IsStatusBarEnabled = false;
                core.Settings.IsZoomControlEnabled = false;
                core.Settings.IsPinchZoomEnabled = false;
                core.Settings.AreDevToolsEnabled = Environment.GetEnvironmentVariable("PP_OVERLAY_DEVTOOLS") == "1";

                core.WebMessageReceived += Core_WebMessageReceived;
                core.NavigationCompleted += (_, args) =>
                {
                    if (!args.IsSuccess)
                        _log("overlay navigation failed: " + args.WebErrorStatus);
                    PushHostStateToPage();
                };

                var url = _baseUrl + "/?overlay=1&mode=" + _mode + "&locked=" + (_clickThrough ? "1" : "0");
                _log("overlay navigate " + url);
                core.Navigate(url);
                _initialized = true;
            }
            catch (Exception ex)
            {
                _log("overlay WebView2 init failed: " + ex);
                MessageBox.Show(
                    "无法初始化地图遮罩层（WebView2）。\n\n错误：" + ex.Message +
                    "\n\n请确认系统已安装 Microsoft Edge WebView2 Runtime。",
                    "地图遮罩层启动失败", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                HideOverlay();
            }
            finally
            {
                _initializing = false;
            }
        }

        private void Core_WebMessageReceived(object? sender, CoreWebView2WebMessageReceivedEventArgs e)
        {
            try
            {
                var json = e.TryGetWebMessageAsString();
                if (string.IsNullOrWhiteSpace(json)) return;
                if (MiniJson.Parse(json) is not Dictionary<string, object> msg) return;
                var type = msg.TryGetValue("type", out var t) ? Convert.ToString(t) : "";
                switch (type)
                {
                    case "overlayReady":
                        if (msg.TryGetValue("mode", out var mObj) && mObj is string mStr &&
                            (mStr == "fullscreen" || mStr == "minimap"))
                        {
                            if (_mode != mStr)
                            {
                                _mode = mStr;
                                ApplyGeometryForCurrentMode(force: true);
                            }
                        }
                        if (msg.TryGetValue("style", out var sObj) && sObj is string sStr &&
                            (sStr == "island" || sStr == "full" || sStr == "markers"))
                        {
                            _style = sStr;
                        }
                        PushHostStateToPage();
                        StateChanged?.Invoke();
                        break;
                    case "setMode":
                        if (msg.TryGetValue("mode", out var modeObj) && modeObj is string modeStr)
                            SetMode(modeStr, syncPage: false);
                        break;
                    case "styleChanged":
                        if (msg.TryGetValue("style", out var styleObj) && styleObj is string styleStr)
                        {
                            _style = styleStr;
                            StateChanged?.Invoke();
                        }
                        break;
                    case "setLocked":
                        if (msg.TryGetValue("locked", out var lockObj))
                            SetClickThrough(Convert.ToBoolean(lockObj), returnFocusToGame: true);
                        break;
                    case "hideOverlay":
                        HideOverlay();
                        break;
                    case "startDrag":
                        if (!_clickThrough && _mode == "minimap" && IsHandleCreated)
                        {
                            ReleaseCapture();
                            SendMessage(Handle, WM_NCLBUTTONDOWN, (IntPtr)HTCAPTION, IntPtr.Zero);
                        }
                        break;
                    case "startResize":
                        if (!_clickThrough && _mode == "minimap" && IsHandleCreated)
                        {
                            var dir = msg.TryGetValue("dir", out var dObj) ? Convert.ToString(dObj) : "";
                            int ht = dir switch
                            {
                                "n" => HTTOP,
                                "s" => HTBOTTOM,
                                "w" => HTLEFT,
                                "e" => HTRIGHT,
                                "nw" => HTTOPLEFT,
                                "ne" => HTTOPRIGHT,
                                "sw" => HTBOTTOMLEFT,
                                "se" => HTBOTTOMRIGHT,
                                _ => 0
                            };
                            if (ht != 0)
                            {
                                ReleaseCapture();
                                SendMessage(Handle, WM_NCLBUTTONDOWN, (IntPtr)ht, IntPtr.Zero);
                            }
                        }
                        break;
                }
            }
            catch (Exception ex)
            {
                _log("overlay message error: " + ex.Message);
            }
        }

        private void PushHostStateToPage()
        {
            if (!_initialized || _webView.CoreWebView2 == null) return;
            try
            {
                var sb = new StringBuilder();
                sb.Append("window.__ppOverlay && window.__ppOverlay.applyHostState({");
                sb.Append("locked:").Append(_clickThrough ? "true" : "false").Append(',');
                sb.Append("mode:").Append(JsString(_mode)).Append(',');
                sb.Append("hotkeys:{");
                sb.Append("toggle:").Append(JsString(_hotkeys.toggleOverlay ?? "Alt+M")).Append(',');
                sb.Append("lock:").Append(JsString(_hotkeys.toggleOverlayLock ?? "Alt+L")).Append(',');
                sb.Append("mode:").Append(JsString(_hotkeys.toggleOverlayMode ?? "Alt+N")).Append(',');
                sb.Append("style:").Append(JsString(_hotkeys.cycleOverlayStyle ?? "Alt+B"));
                sb.Append("}});");
                _ = _webView.CoreWebView2.ExecuteScriptAsync(sb.ToString());
            }
            catch { }
        }

        private static string JsString(string value)
        {
            return "\"" + (value ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", "").Replace("\n", "") + "\"";
        }

        private void TrackGameAndKeepTopMost()
        {
            if (!Visible || !IsHandleCreated) return;
            if (_mode == "fullscreen")
            {
                var target = GetTargetViewportBounds();
                if (target != _lastFullscreenRect && target.Width >= 200 && target.Height >= 200)
                {
                    _lastFullscreenRect = target;
                    Bounds = target;
                }
            }
            // Keep overlay above borderless/DXGI flip-model fullscreen games without stealing focus.
            SetWindowPos(Handle, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
        }

        private void ApplyGeometryForCurrentMode(bool force)
        {
            if (_mode == "fullscreen")
            {
                var rect = GetTargetViewportBounds();
                if (force || rect != _lastFullscreenRect)
                {
                    _lastFullscreenRect = rect;
                    Bounds = rect;
                }
            }
            else
            {
                if (_minimapBounds.IsEmpty || _minimapBounds.Width < 280 || _minimapBounds.Height < 220)
                {
                    var vp = GetTargetViewportBounds();
                    int w = Math.Min(480, Math.Max(320, vp.Width / 3));
                    int h = Math.Min(380, Math.Max(260, vp.Height / 3));
                    _minimapBounds = new Rectangle(vp.Right - w - 24, vp.Top + 24, w, h);
                }
                else
                {
                    _minimapBounds = ClampToVisibleScreens(_minimapBounds);
                }
                Bounds = _minimapBounds;
            }
        }

        private static Rectangle ClampToVisibleScreens(Rectangle rect)
        {
            foreach (var scr in Screen.AllScreens)
            {
                if (scr.Bounds.IntersectsWith(rect))
                    return rect;
            }
            var primary = Screen.PrimaryScreen?.Bounds ?? new Rectangle(0, 0, 1280, 720);
            int w = Math.Min(rect.Width, primary.Width);
            int h = Math.Min(rect.Height, primary.Height);
            return new Rectangle(primary.Right - w - 24, primary.Top + 24, w, h);
        }

        private static IntPtr FindGameWindow()
        {
            try
            {
                var procs = Process.GetProcessesByName("PetitPlanet");
                try
                {
                    foreach (var p in procs)
                    {
                        var h = p.MainWindowHandle;
                        if (h != IntPtr.Zero && IsWindow(h) && IsWindowVisible(h))
                            return h;
                    }
                }
                finally
                {
                    foreach (var p in procs) p.Dispose();
                }
            }
            catch { }

            try
            {
                var byTitle = FindWindow(null, "星布谷地");
                if (byTitle != IntPtr.Zero && IsWindowVisible(byTitle))
                    return byTitle;
            }
            catch { }
            return IntPtr.Zero;
        }

        private static Rectangle GetTargetViewportBounds()
        {
            var hwnd = FindGameWindow();
            if (hwnd != IntPtr.Zero && !IsIconic(hwnd) && GetClientRect(hwnd, out var cr))
            {
                int w = cr.Right - cr.Left;
                int h = cr.Bottom - cr.Top;
                if (w >= 320 && h >= 240)
                {
                    var origin = new POINT { X = cr.Left, Y = cr.Top };
                    if (ClientToScreen(hwnd, ref origin))
                        return new Rectangle(origin.X, origin.Y, w, h);
                }
            }
            return Screen.PrimaryScreen?.Bounds ?? new Rectangle(0, 0, 1920, 1080);
        }

        private void LoadSavedGeometry()
        {
            try
            {
                var path = Path.Combine(_root, "state", "overlay.json");
                if (!File.Exists(path)) return;
                var text = File.ReadAllText(path, Encoding.UTF8);
                if (MiniJson.Parse(text) is not Dictionary<string, object> dict) return;
                if (dict.TryGetValue("mode", out var m) && m is string ms && (ms == "fullscreen" || ms == "minimap"))
                    _mode = ms;
                if (dict.TryGetValue("style", out var s) && s is string ss && (ss == "island" || ss == "full" || ss == "markers"))
                    _style = ss;
                int x = ReadInt(dict, "minimap_x", -1);
                int y = ReadInt(dict, "minimap_y", -1);
                int w = ReadInt(dict, "minimap_w", 460);
                int h = ReadInt(dict, "minimap_h", 360);
                if (x >= -9000 && y >= -9000 && w >= 280 && h >= 220 && (x != -1 || y != -1))
                    _minimapBounds = new Rectangle(x, y, w, h);
            }
            catch { }
        }

        private static int ReadInt(Dictionary<string, object> dict, string key, int fallback)
        {
            if (!dict.TryGetValue(key, out var val) || val == null) return fallback;
            try { return Convert.ToInt32(val, CultureInfo.InvariantCulture); }
            catch { return fallback; }
        }

        private Task SaveMinimapBoundsAsync(Rectangle r)
        {
            var json = string.Format(
                CultureInfo.InvariantCulture,
                "{{\"minimap_x\":{0},\"minimap_y\":{1},\"minimap_w\":{2},\"minimap_h\":{3}}}",
                r.X, r.Y, r.Width, r.Height);
            return SavePatchAsync(json);
        }

        private async Task SavePatchAsync(string json)
        {
            try
            {
                using var req = new HttpRequestMessage(HttpMethod.Post, _baseUrl + "/api/overlay");
                req.Headers.TryAddWithoutValidation("X-PetitPlanet-Action", "1");
                req.Content = new StringContent(json, Encoding.UTF8, "application/json");
                using var resp = await _http.SendAsync(req);
            }
            catch { }
        }
    }
}
