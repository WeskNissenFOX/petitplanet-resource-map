using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Security.Principal;
using System.Text;
using System.Globalization;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Threading;
using Drawing = System.Drawing;
using Forms = System.Windows.Forms;

namespace ResourceMapLauncher
{
    public partial class MainWindow : Window
    {
        private const string BaseUrl = "http://127.0.0.1:8791";
        private const string GithubUrl = "https://github.com/WeskNissenFOX/petitplanet-resource-map";
        private const string AfdianUrl = "https://afdian.com/a/WNF074";

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct PROCESSENTRY32
        {
            public uint dwSize;
            public uint cntUsage;
            public uint th32ProcessID;
            public IntPtr th32DefaultHeapID;
            public uint th32ModuleID;
            public uint cntThreads;
            public uint th32ParentProcessID;
            public int pcPriClassBase;
            public uint dwFlags;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)]
            public string szExeFile;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern IntPtr CreateToolhelp32Snapshot(uint dwFlags, uint th32ProcessID);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        private static extern bool Process32First(IntPtr hSnapshot, ref PROCESSENTRY32 lppe);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        private static extern bool Process32Next(IntPtr hSnapshot, ref PROCESSENTRY32 lppe);
        [DllImport("kernel32.dll")]
        private static extern bool CloseHandle(IntPtr hObject);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr FindWindow(string? lpClassName, string lpWindowName);
        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool RegisterHotKey(IntPtr hWnd, int id, uint fsModifiers, uint vk);
        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool UnregisterHotKey(IntPtr hWnd, int id);

        private enum ServiceState { Stopped, Starting, Running, Stopping, Failed }

        private readonly string _root;
        private readonly HttpClient _http;
        private readonly DispatcherTimer _timer;
        private readonly object _logLock = new();
        private Process? _serverProcess;
        private ServiceState _serviceState = ServiceState.Stopped;
        private bool _busy;
        private bool _exiting;
        private bool _restartingAsAdmin;
        private bool _allowClose;
        private bool _syncingTheme;
        private bool? _lastGameFound;
        private const int WM_HOTKEY = 0x0312;
        private const int HOTKEY_CAPTURE_ID = 0x5101;
        private const int HOTKEY_AUTO_ID = 0x5102;
        private const int HOTKEY_OVERLAY_TOGGLE_ID = 0x5103;
        private const int HOTKEY_OVERLAY_LOCK_ID = 0x5104;
        private const int HOTKEY_OVERLAY_MODE_ID = 0x5105;
        private const int HOTKEY_OVERLAY_STYLE_ID = 0x5106;
        private readonly HttpClient _hotkeyHttp;
        private HwndSource? _hotkeySource;
        private IntPtr _hotkeyHwnd;
        private HotkeySettings _hotkeySettings = new HotkeySettings();
        private OverlayWindow? _overlayWindow;
        private string _lastShownCaptureError = "";
        private bool _captureErrorBusy;
        private ToolboxWindow? _toolbox;
        private SettingsWindow? _settings;
        private Forms.NotifyIcon? _trayIcon;
        private TrayMenuWindow? _trayMenuWindow;
        private bool _closeChoiceOpen;
        private bool _updateChecking;
        private bool _profileReady;
        private bool _startupWarningOpen;
        private string _gameProfile = "auto";
        private string _lastPromptedUpdate = "";
        private bool _installWarningShown;
        // Core files every package must carry. A ZIP downloaded from GitHub can
        // be incomplete, or the user may have copied only the EXE; without these
        // the service would silently fail to start. Check before spawning Python.
        private static readonly string[] RequiredInstallFiles =
        {
            "snapshot_server.py", "snapshot_view.html", "snapshot_collect.py",
            "snapshot.py", "game_process.py", "capture_worker.py",
            "capture_diagnostics.py", "fish_shadow_info.py",
            "live_collector.py", "runtime_reader.py", "decode_metadata.py",
            "entity_extract.py", "codex_collector.py", "world_ops.py",
            "build_terrain_height.py", "field_audit.py", "game_profile.py",
            "runtime\\python.exe"
        };
        private static readonly string[] RequiredInstallDirs = { "runtime", "map-assets", "icons" };

        public MainWindow()
        {
            InitializeComponent();
            WindowFrame.AddRoundedFrame(this, Root, "E_D9C7A5");
            _root = FindRoot();
            AppendLog("启动器启动 root=" + _root + " version=v1.1.1");
            _gameProfile = ReadGameProfile();
            ApplyGameProfileUI();
            _profileReady = true;
            _http = new HttpClient(new HttpClientHandler { UseProxy = false }) { Timeout = TimeSpan.FromSeconds(1.5) };
            _hotkeyHttp = new HttpClient(new HttpClientHandler { UseProxy = false }) { Timeout = TimeSpan.FromSeconds(180) };
            _timer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(2) };
            _timer.Tick += Timer_Tick;
            _timer.Start();
            ThemeManager.ThemeChanged += OnThemeChanged;
            SetState(ServiceState.Stopped);
            UpdateGameStatus();
            EnsureTrayIcon();
        }

        private string GameProfilePath => Path.Combine(_root, "state", "game_profile.json");

        private string ReadGameProfile()
        {
            var value = "auto";
            try
            {
                var path = GameProfilePath;
                if (File.Exists(path))
                {
                    var text = File.ReadAllText(path, Encoding.UTF8);
                    foreach (var candidate in new[] { "auto", "domestic", "international" })
                    {
                        if (text.IndexOf("\"" + candidate + "\"", StringComparison.OrdinalIgnoreCase) >= 0)
                        {
                            value = candidate;
                            break;
                        }
                    }
                }
            }
            catch { }
            return value;
        }

        private void WriteGameProfile(string value)
        {
            try
            {
                var dir = Path.Combine(_root, "state");
                Directory.CreateDirectory(dir);
                File.WriteAllText(GameProfilePath,
                    "{\"profile\":\"" + value + "\"}\n",
                    new UTF8Encoding(false));
            }
            catch (Exception ex)
            {
                AppendLog("保存游戏区服设置失败：" + ex.Message);
            }
        }

        private void ApplyGameProfileUI()
        {
            try
            {
                ProfileAuto.IsChecked = _gameProfile == "auto";
                ProfileDomestic.IsChecked = _gameProfile == "domestic";
                ProfileInternational.IsChecked = _gameProfile == "international";
            }
            catch { }
        }

        private void UpdateProfileControls()
        {
            try
            {
                var canChange = _serviceState == ServiceState.Stopped || _serviceState == ServiceState.Failed;
                ProfileAuto.IsEnabled = canChange;
                ProfileDomestic.IsEnabled = canChange;
                ProfileInternational.IsEnabled = canChange;
                var tip = canChange
                    ? "游戏区服：自动按配置/元数据判断；也可手动强制国服或国际服。切换后下一次抓取生效。"
                    : "本地服务已启动，区服已锁定。请先停止服务，再切换区服。";
                ProfileAuto.ToolTip = tip;
                ProfileDomestic.ToolTip = tip;
                ProfileInternational.ToolTip = tip;
            }
            catch { }
        }

        private void GameProfile_Checked(object sender, RoutedEventArgs e)
        {
            if (!_profileReady) return;
            if (_serviceState != ServiceState.Stopped && _serviceState != ServiceState.Failed)
            {
                ApplyGameProfileUI();
                return;
            }
            if (sender is not RadioButton radio || radio.Tag is not string value) return;
            if (value != "auto" && value != "domestic" && value != "international") return;
            if (_gameProfile == value) return;
            _gameProfile = value;
            WriteGameProfile(value);
            AppendLog("游戏区服设置：" + value + "（下一次抓取生效）");
        }

        private static string FindRoot()
        {
            var env = Environment.GetEnvironmentVariable("PP_ROOT");
            if (!string.IsNullOrWhiteSpace(env) && File.Exists(Path.Combine(env, "snapshot_server.py")))
                return Path.GetFullPath(env);

            var dir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
            for (var i = 0; i < 5 && !string.IsNullOrEmpty(dir); i++)
            {
                if (File.Exists(Path.Combine(dir, "snapshot_server.py")))
                    return dir;
                var parent = Directory.GetParent(dir);
                if (parent == null) break;
                dir = parent.FullName;
            }
            return AppDomain.CurrentDomain.BaseDirectory;
        }

        private string FindPython()
        {
            var bundled = Path.Combine(_root, "runtime", "python.exe");
            if (File.Exists(bundled)) return bundled;
            return "python.exe";
        }

        private List<string> MissingInstallFiles()
        {
            var missing = new List<string>();
            foreach (var rel in RequiredInstallFiles)
            {
                if (!File.Exists(Path.Combine(_root, rel))) missing.Add(rel.Replace("\\\\", "\\"));
            }
            foreach (var dir in RequiredInstallDirs)
            {
                if (!Directory.Exists(Path.Combine(_root, dir))) missing.Add(dir + "\\");
            }
            return missing;
        }

        private bool CheckInstallComplete()
        {
            var missing = MissingInstallFiles();
            if (missing.Count == 0) return true;

            AppendLog("启动前检查失败：安装文件不完整，缺少 " + string.Join("、", missing));
            SetState(ServiceState.Failed);
            ServiceHint.Text = "安装文件不完整，请重新下载完整 ZIP 并重新解压后再试。";
            if (!_installWarningShown)
            {
                _installWarningShown = true;
                var detail = string.Join("\n", missing.Take(12).Select(m => "  · " + m));
                if (missing.Count > 12) detail += "\n  · 等共 " + missing.Count + " 项";
                var nested = "";
                try
                {
                    var child = Directory.Exists(_root)
                        ? Directory.GetDirectories(_root).FirstOrDefault(d => File.Exists(Path.Combine(d, "snapshot_server.py")))
                        : null;
                    if (child != null)
                        nested = "\n\n检测到文件实际位于子目录：\n" + child +
                                 "\n请进入该子目录运行程序，或重新完整解压到当前目录。";
                }
                catch { }
                MessageBox.Show(this,
                    "安装文件不完整，无法启动本地服务。\n\n缺少：\n" + detail + nested +
                    "\n\n请重新下载完整的 Release ZIP，并完整解压后再运行。\n" +
                    "不要只复制 EXE，也不要使用 GitHub 上的 “Source code” 源码压缩包。\n" +
                    "如果已经重新下载，请先删除旧目录再重新解压，避免旧文件混入。\n\n" +
                    "当前目录：" + _root + "\n" +
                    "日志：" + Path.Combine(_root, "state", "launcher.log"),
                    "安装文件不完整",
                    MessageBoxButton.OK, MessageBoxImage.Warning);
            }
            DisposeServerProcess();
            return false;
        }

        private static bool IsAdministrator()
        {
            try
            {
                using var identity = WindowsIdentity.GetCurrent();
                var principal = new WindowsPrincipal(identity);
                return principal.IsInRole(WindowsBuiltInRole.Administrator);
            }
            catch { return false; }
        }

        protected override void OnSourceInitialized(EventArgs e)
        {
            base.OnSourceInitialized(e);
            _hotkeyHwnd = new WindowInteropHelper(this).Handle;
            if (_hotkeyHwnd != IntPtr.Zero)
            {
                _hotkeySource = HwndSource.FromHwnd(_hotkeyHwnd);
                _hotkeySource?.AddHook(HotkeyWndProc);
            }
            LoadHotkeySettings();
            ApplyHotkeys(notify: false);
        }

        protected override void OnClosed(EventArgs e)
        {
            _timer.Stop();
            ThemeManager.ThemeChanged -= OnThemeChanged;
            UnregisterHotkeys();
            _hotkeySource?.RemoveHook(HotkeyWndProc);
            DisposeOverlayWindow();
            try { _hotkeyHttp.Dispose(); } catch { }
            try { _http.Dispose(); } catch { }
            DisposeTrayIcon();
            base.OnClosed(e);
        }

        private IntPtr HotkeyWndProc(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
        {
            if (msg == WM_HOTKEY)
            {
                int id = wParam.ToInt32();
                if (id == HOTKEY_CAPTURE_ID)
                {
                    handled = true;
                    _ = HotkeyCaptureAsync();
                }
                else if (id == HOTKEY_AUTO_ID)
                {
                    handled = true;
                    _ = HotkeyToggleAutoAsync();
                }
                else if (id == HOTKEY_OVERLAY_TOGGLE_ID)
                {
                    handled = true;
                    _ = ToggleOverlayAsync(fromHotkey: true);
                }
                else if (id == HOTKEY_OVERLAY_LOCK_ID)
                {
                    handled = true;
                    ToggleOverlayLock();
                }
                else if (id == HOTKEY_OVERLAY_MODE_ID)
                {
                    handled = true;
                    ToggleOverlayMode();
                }
                else if (id == HOTKEY_OVERLAY_STYLE_ID)
                {
                    handled = true;
                    _ = CycleOverlayStyleAsync();
                }
            }
            return IntPtr.Zero;
        }

        private void LoadHotkeySettings()
        {
            try
            {
                var path = Path.Combine(_root, "state", "hotkeys.json");
                if (!File.Exists(path)) return;
                var rawText = File.ReadAllText(path, Encoding.UTF8);
                using var fs = File.OpenRead(path);
                var dto = (HotkeySettings?)new DataContractJsonSerializer(typeof(HotkeySettings)).ReadObject(fs);
                if (dto != null)
                {
                    _hotkeySettings = dto;
                    if (_hotkeySettings.capture == null) _hotkeySettings.capture = "";
                    if (_hotkeySettings.toggleAuto == null) _hotkeySettings.toggleAuto = "";
                    if (!rawText.Contains("\"toggleOverlay\"")) _hotkeySettings.toggleOverlay = "Alt+M";
                    else if (_hotkeySettings.toggleOverlay == null) _hotkeySettings.toggleOverlay = "";
                    if (!rawText.Contains("\"toggleOverlayLock\"")) _hotkeySettings.toggleOverlayLock = "Alt+L";
                    else if (_hotkeySettings.toggleOverlayLock == null) _hotkeySettings.toggleOverlayLock = "";
                    if (!rawText.Contains("\"toggleOverlayMode\"")) _hotkeySettings.toggleOverlayMode = "Alt+N";
                    else if (_hotkeySettings.toggleOverlayMode == null) _hotkeySettings.toggleOverlayMode = "";
                    if (!rawText.Contains("\"cycleOverlayStyle\"")) _hotkeySettings.cycleOverlayStyle = "Alt+B";
                    else if (_hotkeySettings.cycleOverlayStyle == null) _hotkeySettings.cycleOverlayStyle = "";
                }
            }
            catch (Exception ex)
            {
                AppendLog("hotkeys load failed: " + ex.Message);
            }
        }

        private void SaveHotkeySettings()
        {
            try
            {
                Directory.CreateDirectory(Path.Combine(_root, "state"));
                var path = Path.Combine(_root, "state", "hotkeys.json");
                using var fs = File.Create(path);
                new DataContractJsonSerializer(typeof(HotkeySettings)).WriteObject(fs, _hotkeySettings);
            }
            catch (Exception ex)
            {
                AppendLog("hotkeys save failed: " + ex.Message);
            }
        }

        private void UnregisterHotkeys()
        {
            if (_hotkeyHwnd == IntPtr.Zero) return;
            foreach (var id in new[] { HOTKEY_CAPTURE_ID, HOTKEY_AUTO_ID, HOTKEY_OVERLAY_TOGGLE_ID, HOTKEY_OVERLAY_LOCK_ID, HOTKEY_OVERLAY_MODE_ID, HOTKEY_OVERLAY_STYLE_ID })
            {
                try { UnregisterHotKey(_hotkeyHwnd, id); } catch { }
            }
        }

        private void TryRegisterOneHotkey(int id, string? binding, string label, List<string> failures)
        {
            if (string.IsNullOrWhiteSpace(binding)) return;
            if (HotkeyUtil.TryParse(binding, out var mods, out var vk, out _) &&
                RegisterHotKey(_hotkeyHwnd, id, mods | HotkeyUtil.MOD_NOREPEAT, vk))
            {
                AppendLog("hotkey " + label + "=" + binding);
            }
            else
            {
                failures.Add(label + "：" + binding);
                AppendLog("hotkey register failed: " + label + "=" + binding);
            }
        }

        private bool ApplyHotkeys(bool notify)
        {
            UnregisterHotkeys();
            var failures = new List<string>();
            TryRegisterOneHotkey(HOTKEY_CAPTURE_ID, _hotkeySettings.capture, "抓取一次", failures);
            TryRegisterOneHotkey(HOTKEY_AUTO_ID, _hotkeySettings.toggleAuto, "开始/停止持续抓取", failures);
            TryRegisterOneHotkey(HOTKEY_OVERLAY_TOGGLE_ID, _hotkeySettings.toggleOverlay, "显示/隐藏遮罩层", failures);
            TryRegisterOneHotkey(HOTKEY_OVERLAY_LOCK_ID, _hotkeySettings.toggleOverlayLock, "锁定/解锁鼠标穿透", failures);
            TryRegisterOneHotkey(HOTKEY_OVERLAY_MODE_ID, _hotkeySettings.toggleOverlayMode, "切换全屏/小地图", failures);
            TryRegisterOneHotkey(HOTKEY_OVERLAY_STYLE_ID, _hotkeySettings.cycleOverlayStyle, "切换遮罩透明样式", failures);

            _overlayWindow?.UpdateHotkeys(_hotkeySettings);
            UpdateOverlayUI();

            if (failures.Count > 0)
            {
                if (notify)
                {
                    UnregisterHotkeys();
                    MessageBox.Show(this,
                        "以下快捷键已被其他程序占用或不受支持，未生效：\n\n" + string.Join("\n", failures),
                        "快捷键注册失败", MessageBoxButton.OK, MessageBoxImage.Warning);
                }
                return false;
            }
            return true;
        }

        private OverlayWindow EnsureOverlayWindow()
        {
            if (_overlayWindow == null || _overlayWindow.IsDisposed)
            {
                _overlayWindow = new OverlayWindow(_root, BaseUrl, _hotkeySettings, AppendLog);
                _overlayWindow.StateChanged += () => Dispatcher.BeginInvoke(new Action(UpdateOverlayUI));
            }
            return _overlayWindow;
        }

        private void DisposeOverlayWindow()
        {
            try
            {
                if (_overlayWindow != null && !_overlayWindow.IsDisposed)
                    _overlayWindow.ForceClose();
            }
            catch { }
            _overlayWindow = null;
        }

        private async Task ToggleOverlayAsync(bool fromHotkey)
        {
            if (_serviceState != ServiceState.Running)
            {
                if (!fromHotkey)
                    ShowError("请先启动本地服务，再开启地图遮罩层。");
                else
                    AppendLog("hotkey overlay ignored: service not running");
                return;
            }
            var ov = EnsureOverlayWindow();
            if (ov.IsOverlayVisible)
            {
                ov.HideOverlay();
                AppendLog("overlay hidden");
            }
            else
            {
                // If triggered inside fullscreen game via hotkey, open directly in click-through locked mode
                // so gameplay is never interrupted; if opened from the launcher button, open unlocked so
                // the user immediately sees the toolbar and can adjust opacity/position/filters.
                bool startLocked = fromHotkey && ov.IsGameForeground();
                await ov.ShowOverlayAsync(startLocked);
                AppendLog("overlay shown mode=" + ov.Mode + " locked=" + ov.IsClickThrough);
            }
            UpdateOverlayUI();
        }

        private void ToggleOverlayLock()
        {
            if (_overlayWindow == null || _overlayWindow.IsDisposed || !_overlayWindow.IsOverlayVisible)
            {
                AppendLog("overlay lock toggle ignored: overlay not visible");
                return;
            }
            _overlayWindow.SetClickThrough(!_overlayWindow.IsClickThrough, returnFocusToGame: true);
            AppendLog("overlay clickThrough=" + _overlayWindow.IsClickThrough);
            UpdateOverlayUI();
        }

        private void ToggleOverlayMode()
        {
            if (_overlayWindow == null || _overlayWindow.IsDisposed || !_overlayWindow.IsOverlayVisible)
            {
                AppendLog("overlay mode toggle ignored: overlay not visible");
                return;
            }
            _overlayWindow.ToggleMode();
            AppendLog("overlay mode=" + _overlayWindow.Mode);
            UpdateOverlayUI();
        }

        private async Task CycleOverlayStyleAsync()
        {
            if (_overlayWindow == null || _overlayWindow.IsDisposed || !_overlayWindow.IsOverlayVisible)
            {
                AppendLog("overlay style toggle ignored: overlay not visible");
                return;
            }
            await _overlayWindow.CycleStyleAsync();
            AppendLog("overlay style=" + _overlayWindow.VisualStyle);
            UpdateOverlayUI();
        }

        private void UpdateOverlayUI()
        {
            try
            {
                bool running = _serviceState == ServiceState.Running;
                bool visible = _overlayWindow != null && !_overlayWindow.IsDisposed && _overlayWindow.IsOverlayVisible;
                bool locked = visible && _overlayWindow!.IsClickThrough;
                string modeName = visible && _overlayWindow!.Mode == "minimap" ? "悬浮小地图" : "全屏遮罩";
                string hkToggle = string.IsNullOrWhiteSpace(_hotkeySettings.toggleOverlay) ? "未设" : _hotkeySettings.toggleOverlay!;
                string hkLock = string.IsNullOrWhiteSpace(_hotkeySettings.toggleOverlayLock) ? "未设" : _hotkeySettings.toggleOverlayLock!;
                string hkMode = string.IsNullOrWhiteSpace(_hotkeySettings.toggleOverlayMode) ? "未设" : _hotkeySettings.toggleOverlayMode!;

                if (OverlayButton != null)
                {
                    OverlayButton.IsEnabled = running;
                    OverlayButton.ToolTip = running
                        ? "在全屏/无边框游戏上方叠加半透明地图（快捷键：" + hkToggle + " 显隐，" + hkLock + " 穿透，" + hkMode + " 切换全屏/小地图）"
                        : "请先启动本地服务，再开启地图遮罩层";
                }
                if (OverlayLabel != null)
                    OverlayLabel.Text = visible ? "隐藏遮罩层" : "地图遮罩层";
                if (OverlayLockButton != null)
                {
                    OverlayLockButton.Visibility = (running && visible) ? Visibility.Visible : Visibility.Collapsed;
                    OverlayLockButton.Content = locked ? "解锁交互" : "锁定穿透";
                }
                if (running && ServiceHint != null)
                {
                    ServiceHint.Text = visible
                        ? "遮罩已开启（" + modeName + " · " + (locked ? "鼠标穿透中" : "可拖动交互") + "）· " + hkLock + " 穿透 · " + hkToggle + " 显隐"
                        : "浏览器打开地图，或开启半透明游戏遮罩 · " + hkToggle + " 显隐 · " + hkLock + " 穿透 · " + hkMode + " 切换形态";
                }
            }
            catch { }
        }

        private async void OverlayButton_Click(object sender, RoutedEventArgs e) => await ToggleOverlayAsync(fromHotkey: false);

        private void OverlayLockButton_Click(object sender, RoutedEventArgs e) => ToggleOverlayLock();

        private void HotkeyButton_Click(object sender, RoutedEventArgs e) => OpenHotkeySettings();

        private void OpenHotkeySettings()
        {
            var old = _hotkeySettings;
            var dlg = new HotkeyWindow(_hotkeySettings) { Owner = this };
            if (dlg.ShowDialog() != true) return;
            _hotkeySettings = dlg.Result;
            if (!ApplyHotkeys(notify: true))
            {
                _hotkeySettings = old;
                ApplyHotkeys(notify: false);
                return;
            }
            SaveHotkeySettings();
        }

        private static T? ReadJson<T>(string json) where T : class
        {
            try
            {
                using var ms = new MemoryStream(Encoding.UTF8.GetBytes(json));
                return (T?)new DataContractJsonSerializer(typeof(T)).ReadObject(ms);
            }
            catch { return null; }
        }

        private async Task<AutoStatusDto?> GetAutoStatusAsync()
        {
            try
            {
                using var resp = await _hotkeyHttp.GetAsync(BaseUrl + "/api/auto/status");
                if (!resp.IsSuccessStatusCode) return null;
                return ReadJson<AutoStatusDto>(await resp.Content.ReadAsStringAsync());
            }
            catch (Exception ex)
            {
                AppendLog("hotkey auto status failed: " + ex.Message);
                return null;
            }
        }

        private async Task HotkeyCaptureAsync()
        {
            if (_serviceState != ServiceState.Running)
            {
                AppendLog("hotkey capture ignored: service not running");
                return;
            }
            try
            {
                using var req = new HttpRequestMessage(HttpMethod.Post, BaseUrl + "/api/snapshot/capture");
                req.Headers.TryAddWithoutValidation("X-PetitPlanet-Action", "1");
                using var resp = await _hotkeyHttp.SendAsync(req);
                AppendLog(resp.IsSuccessStatusCode ? "hotkey capture ok" : "hotkey capture failed: HTTP " + (int)resp.StatusCode);
            }
            catch (Exception ex)
            {
                AppendLog("hotkey capture failed: " + ex.Message);
            }
        }

        private async Task HotkeyToggleAutoAsync()
        {
            if (_serviceState != ServiceState.Running)
            {
                AppendLog("hotkey auto ignored: service not running");
                return;
            }
            var status = await GetAutoStatusAsync();
            if (status == null)
            {
                AppendLog("hotkey auto failed: cannot read auto status");
                return;
            }
            bool on = !status.on;
            double interval = status.interval > 0 ? status.interval : 10.0;
            try
            {
                using var req = new HttpRequestMessage(HttpMethod.Post, BaseUrl + "/api/auto");
                req.Headers.TryAddWithoutValidation("X-PetitPlanet-Action", "1");
                req.Content = new StringContent(
                    "{\"on\":" + (on ? "true" : "false") + ",\"interval\":" +
                    interval.ToString("0.###", CultureInfo.InvariantCulture) + "}",
                    Encoding.UTF8, "application/json");
                using var resp = await _hotkeyHttp.SendAsync(req);
                AppendLog((on ? "hotkey auto on" : "hotkey auto off") +
                          (resp.IsSuccessStatusCode ? " ok" : " failed: HTTP " + (int)resp.StatusCode));
            }
            catch (Exception ex)
            {
                AppendLog("hotkey auto failed: " + ex.Message);
            }
        }

        private async void RestartAsAdministrator()
        {
            if (_restartingAsAdmin) return;
            _restartingAsAdmin = true;
            try
            {
                // Do not start the elevated instance while this process still
                // owns the single-instance mutex. Stop the local service, then
                // start a hidden helper that waits for this PID to exit and
                // only then launches the elevated copy. This removes the
                // "already running" race during admin restart.
                if (_serviceState != ServiceState.Stopped || _serverProcess != null)
                    await StopServiceAsync(force: true);
                var exe = Process.GetCurrentProcess().MainModule!.FileName;
                var oldPid = Process.GetCurrentProcess().Id;
                var script = $"Wait-Process -Id {oldPid} -Timeout 20 -ErrorAction SilentlyContinue; " +
                             $"Start-Process -FilePath '{exe.Replace("'", "''")}' -Verb RunAs";
                var psi = new ProcessStartInfo("powershell.exe",
                    "-NoProfile -WindowStyle Hidden -Command \"" + script.Replace("\"", "\"") + "\"")
                {
                    UseShellExecute = true,
                    CreateNoWindow = true,
                    WindowStyle = ProcessWindowStyle.Hidden
                };
                Process.Start(psi);
                _allowClose = true;
                Close();
            }
            catch (Exception ex)
            {
                _restartingAsAdmin = false;
                try
                {
                    MessageBox.Show(this, "无法以管理员身份重新启动：" + ex.Message,
                        "重启失败", MessageBoxButton.OK, MessageBoxImage.Warning);
                }
                catch { }
            }
        }

        private async Task<SnapshotStatusDto?> GetSnapshotStatusAsync()
        {
            try
            {
                using var resp = await _http.GetAsync(BaseUrl + "/api/snapshot/status");
                if (!resp.IsSuccessStatusCode) return null;
                return ReadJson<SnapshotStatusDto>(await resp.Content.ReadAsStringAsync());
            }
            catch { return null; }
        }

        private async Task CheckCaptureErrorAsync()
        {
            if (_captureErrorBusy) return;
            _captureErrorBusy = true;
            try
            {
                var status = await GetSnapshotStatusAsync();
                if (status == null) return;
                var error = status.last_error ?? "";
                if (string.IsNullOrEmpty(error))
                {
                    _lastShownCaptureError = "";
                    return;
                }
                if (string.Equals(error, _lastShownCaptureError, StringComparison.Ordinal)) return;
                _lastShownCaptureError = error;
                var kind = status.last_error_kind ?? "";
                bool permission = kind == "permission" ||
                    error.Contains("WinError 5") || error.Contains("拒绝访问") || error.Contains("Access is denied");
                bool resources = kind == "commit_limit" ||
                    error.Contains("1455") || error.Contains("1450") || error.Contains("PssCaptureSnapshot");
                if (permission)
                {
                    var choice = MessageBox.Show(this,
                        "读取游戏进程被拒绝。\n\n常见原因：游戏以管理员权限运行，而本软件不是管理员。\n" +
                        "请以管理员身份重新启动本软件后重试。\n\n是否现在以管理员身份重新启动？",
                        "抓取被拒绝 · 需要管理员权限", MessageBoxButton.YesNo, MessageBoxImage.Warning);
                    if (choice == MessageBoxResult.Yes) RestartAsAdministrator();
                }
                else if (resources)
                {
                    MessageBox.Show(this,
                        "PSS 快照失败：系统资源或内存不足（错误 1450/1455）。\n\n" +
                        "请关闭其他占用内存的程序，增大 Windows 虚拟内存/页面文件，或重启游戏/电脑后再试。\n\n" +
                        "这不是权限问题，也不代表游戏文件损坏。",
                        "抓取失败 · 系统资源不足", MessageBoxButton.OK, MessageBoxImage.Warning);
                }
                else
                {
                    var detail = error.Length > 600 ? error.Substring(0, 600) + "…" : error;
                    var profileName = _gameProfile == "international" ? "国际服"
                        : _gameProfile == "domestic" ? "国服" : "自动";
                    MessageBox.Show(this,
                        "最近一次抓取失败：\n" + detail +
                        "\n\n当前游戏区服设置为：" + profileName +
                        "。\n如果与当前游戏不符，请先停止本地服务，再切换到“自动”或正确区服，重新启动服务后抓取。",
                        "抓取失败", MessageBoxButton.OK, MessageBoxImage.Warning);
                }
            }
            catch { }
            finally { _captureErrorBusy = false; }
        }

        private async void Window_Loaded(object sender, RoutedEventArgs e)
        {
            UpdateGameStatus();
            if (!IsAdministrator())
            {
                var choice = MessageBox.Show(this,
                    "读取游戏进程需要管理员权限。当前不是管理员运行，抓取会失败。\n\n是否以管理员身份重新启动本软件？",
                    "需要管理员权限", MessageBoxButton.YesNo, MessageBoxImage.Warning);
                if (choice == MessageBoxResult.Yes)
                {
                    RestartAsAdministrator();
                    return;
                }
            }
            UpdateThemeButton();
            ShowAnnouncement();
            await Task.Delay(600);
            _ = CheckForUpdatesAsync(silent: true);
        }

        private async Task CheckForUpdatesAsync(bool silent)
        {
            if (_updateChecking) return;
            _updateChecking = true;
            try
            {
                var info = await UpdateChecker.CheckAsync();
                if (info == null)
                {
                    if (!silent)
                    {
                        MessageBox.Show(this,
                            "当前已是最新版本：" + UpdateChecker.CurrentVersion,
                            "检查更新", MessageBoxButton.OK, MessageBoxImage.Information);
                    }
                    return;
                }
                if (silent && string.Equals(info.Version, _lastPromptedUpdate, StringComparison.OrdinalIgnoreCase))
                    return;
                _lastPromptedUpdate = info.Version;
                string? installZip = null;
                var win = new UpdateWindow(info) { Owner = this };
                win.InstallRequested += zip => { installZip = zip; win.Close(); };
                win.ShowDialog();
                if (!string.IsNullOrWhiteSpace(installZip))
                    await InstallUpdateAsync(installZip!, info.Version);
            }
            catch (Exception ex)
            {
                AppendLog("检查更新失败：" + ex.Message);
                if (!silent)
                {
                    MessageBox.Show(this,
                        "检查更新失败：" + ex.Message + "\n\n请稍后重试，或直接打开 GitHub Releases 页面。",
                        "检查更新", MessageBoxButton.OK, MessageBoxImage.Warning);
                }
            }
            finally
            {
                _updateChecking = false;
            }
        }

        private async Task InstallUpdateAsync(string zipPath, string version)
        {
            try
            {
                if (!File.Exists(zipPath))
                    throw new FileNotFoundException("更新包不存在", zipPath);

                var tempRoot = Path.Combine(Path.GetTempPath(), "PetitPlanetUpdate", SafePathPart(version));
                var extract = Path.Combine(tempRoot, "extract");
                if (Directory.Exists(extract)) Directory.Delete(extract, true);
                Directory.CreateDirectory(extract);
                ZipFile.ExtractToDirectory(zipPath, extract);
                var newExe = Path.Combine(extract, "PetitPlanetMap.exe");
                if (!File.Exists(newExe))
                    newExe = Path.Combine(extract, "星布谷地资源地图.exe");
                if (!File.Exists(newExe))
                    throw new InvalidOperationException("更新包内没有找到启动器，无法自动安装");

                if (_serviceState != ServiceState.Stopped || _serverProcess != null)
                    await StopServiceAsync(force: true);

                // Prefer the ASCII entry executable after the update. A Chinese
                // exe filename can fail to start on some Windows 11 machines.
                var exe = Path.Combine(_root, "PetitPlanetMap.exe");
                if (!File.Exists(exe) && !File.Exists(Path.Combine(extract, "PetitPlanetMap.exe")))
                    exe = Process.GetCurrentProcess().MainModule!.FileName;
                var oldPid = Process.GetCurrentProcess().Id;
                var script = Path.Combine(tempRoot, "apply-update.ps1");
                File.WriteAllText(script,
                    "param([int]$WaitPid,[string]$Source,[string]$Dest,[string]$Exe,[string]$Zip)\r\n" +
                    "$ErrorActionPreference='Stop'\r\n" +
                    "$base=Split-Path -Parent $Source\r\n" +
                    "$log=Join-Path $base 'install.log'\r\n" +
                    "function Write-Log($m){ try{ Add-Content -LiteralPath $log -Value ((Get-Date -Format s)+' '+$m) }catch{} }\r\n" +
                    "Write-Log 'start'\r\n" +
                    "try {\r\n" +
                    "  for($i=0;$i -lt 300;$i++){ if(-not (Get-Process -Id $WaitPid -ErrorAction SilentlyContinue)){ break }; Start-Sleep -Milliseconds 200 }\r\n" +
                    "  Start-Sleep -Milliseconds 600\r\n" +
                    "  $ok=$false\r\n" +
                    "  for($attempt=0;$attempt -lt 40 -and -not $ok;$attempt++){\r\n" +
                    "    try {\r\n" +
                    "      Get-ChildItem -LiteralPath $Source -Force | Where-Object { $_.Name -ne 'state' } | ForEach-Object {\r\n" +
                    "        $target=Join-Path $Dest $_.Name\r\n" +
                    "        if(Test-Path -LiteralPath $target){ Remove-Item -LiteralPath $target -Recurse -Force -ErrorAction Stop }\r\n" +
                    "        Copy-Item -LiteralPath $_.FullName -Destination $target -Recurse -Force -ErrorAction Stop\r\n" +
                    "      }\r\n" +
                    "      $ok=$true\r\n" +
                    "    } catch {\r\n" +
                    "      Write-Log ('retry '+$_.Exception.Message)\r\n" +
                    "      Start-Sleep -Milliseconds 500\r\n" +
                    "    }\r\n" +
                    "  }\r\n" +
                    "  Write-Log ('copy='+$ok)\r\n" +
                    "  if($ok){\r\n" +
                    "    try { if(Test-Path -LiteralPath $Zip){ Remove-Item -LiteralPath $Zip -Force -ErrorAction SilentlyContinue } } catch {}\r\n" +
                    "    try { Remove-Item -LiteralPath $Source -Recurse -Force -ErrorAction SilentlyContinue } catch {}\r\n" +
                    "    Write-Log 'zip cleaned'\r\n" +
                    "  }\r\n" +
                    "} catch { Write-Log ('error '+$_.Exception.Message) }\r\n" +
                    "try { Start-Process -FilePath $Exe -WorkingDirectory $Dest } catch { Write-Log ('launch '+$_.Exception.Message) }\r\n",
                    Encoding.ASCII);

                var args = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File " + QuoteArg(script) +
                           " -WaitPid " + oldPid +
                           " -Source " + QuoteArg(extract) +
                           " -Dest " + QuoteArg(_root) +
                           " -Exe " + QuoteArg(exe) +
                           " -Zip " + QuoteArg(zipPath);
                var psi = new ProcessStartInfo("powershell.exe", args)
                {
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    WindowStyle = ProcessWindowStyle.Hidden
                };
                Process.Start(psi);
                AppendLog("开始安装更新 " + version + "，程序将自动重启");
                _allowClose = true;
                Close();
            }
            catch (Exception ex)
            {
                AppendLog("安装更新失败：" + ex);
                MessageBox.Show(this,
                    "自动安装准备失败：" + ex.Message + "\n\n下载文件仍保留，可手动解压覆盖；state 缓存不会被删除。",
                    "更新安装失败", MessageBoxButton.OK, MessageBoxImage.Warning);
            }
        }

        private static string SafePathPart(string value)
        {
            var v = (value ?? "").Trim().TrimStart('v', 'V');
            foreach (var c in Path.GetInvalidFileNameChars()) v = v.Replace(c, '_');
            return string.IsNullOrWhiteSpace(v) ? "latest" : v;
        }

        private static string QuoteArg(string value)
        {
            return "\"" + (value ?? "").Replace("\"", "\\\"") + "\"";
        }

        private void ShowAnnouncement()
        {
            var window = new AnnouncementWindow { Owner = this };
            window.ShowDialog();
        }

        private void Window_SizeChanged(object sender, SizeChangedEventArgs e)
        {
            if (Root.ActualWidth > 0 && Root.ActualHeight > 0)
                Root.Clip = new RectangleGeometry(new Rect(0, 0, Root.ActualWidth, Root.ActualHeight), 16, 16);
        }

        private void Window_Closing(object? sender, CancelEventArgs e)
        {
            if (_allowClose) return;
            e.Cancel = true;
            _ = ShowCloseChoiceAsync();
        }

        private void TitleBar_MouseLeftButtonDown(object sender, MouseButtonEventArgs e)
        {
            if (e.ButtonState != MouseButtonState.Pressed) return;
            if (FindParent<Button>(e.OriginalSource as DependencyObject) != null) return;
            try
            {
                if (e.ClickCount == 2) return;
                DragMove();
            }
            catch { }
        }

        private static T? FindParent<T>(DependencyObject? child) where T : DependencyObject
        {
            while (child != null)
            {
                if (child is T match) return match;
                child = VisualTreeHelper.GetParent(child);
            }
            return null;
        }

        private void Minimize_Click(object sender, RoutedEventArgs e) => WindowState = WindowState.Minimized;

        private void Close_Click(object sender, RoutedEventArgs e) => _ = ShowCloseChoiceAsync();

        private void ExitButton_Click(object sender, RoutedEventArgs e) => _ = RequestExitAsync();

        private void TrayButton_Click(object sender, RoutedEventArgs e) => MinimizeToTray();

        private async Task ShowCloseChoiceAsync()
        {
            if (_exiting || _closeChoiceOpen) return;
            _closeChoiceOpen = true;
            try
            {
                var serviceRunning = _serviceState != ServiceState.Stopped || _serverProcess != null;
                var dialog = new CloseChoiceWindow(serviceRunning) { Owner = this };
                dialog.ShowDialog();
                if (dialog.Result == CloseChoiceResult.MinimizeToTray)
                    MinimizeToTray();
                else if (dialog.Result == CloseChoiceResult.Exit)
                    await ExitWithoutPromptAsync();
            }
            finally
            {
                _closeChoiceOpen = false;
            }
        }

        private void MinimizeToTray()
        {
            try { _trayMenuWindow?.Close(); } catch { }
            try
            {
                foreach (var window in Application.Current.Windows.Cast<Window>().Where(w => !ReferenceEquals(w, this)).ToList())
                {
                    try { window.Close(); } catch { }
                }
            }
            catch { }
            WindowState = WindowState.Normal;
            EnsureTrayIcon();
            if (_trayIcon != null) _trayIcon.Visible = true;
            ShowInTaskbar = false;
            Hide();
            AppendLog("已最小化到系统托盘");
        }

        private void RestoreFromTray()
        {
            try { _trayMenuWindow?.Close(); } catch { }
            ShowInTaskbar = true;
            Show();
            WindowState = WindowState.Normal;
            try { Activate(); } catch { }
        }

        private void ShowTrayMenu()
        {
            if (_exiting) return;
            try { _trayMenuWindow?.Close(); } catch { }
            var serviceRunning = _serviceState == ServiceState.Running || _serviceState == ServiceState.Starting;
            var busy = _busy || _serviceState == ServiceState.Starting || _serviceState == ServiceState.Stopping;
            var status = _serviceState switch
            {
                ServiceState.Running => "服务运行中",
                ServiceState.Starting => "服务启动中…",
                ServiceState.Stopping => "服务停止中…",
                ServiceState.Failed => "服务启动失败",
                _ => "服务已停止"
            };
            bool overlayVisible = _overlayWindow != null && !_overlayWindow.IsDisposed && _overlayWindow.IsOverlayVisible;
            bool overlayLocked = overlayVisible && _overlayWindow!.IsClickThrough;
            var menu = new TrayMenuWindow(serviceRunning, busy, status, overlayVisible, overlayLocked,
                () => OpenUrl(BaseUrl + "/"),
                () => _ = ToggleOverlayAsync(fromHotkey: false),
                ToggleOverlayLock,
                () =>
                {
                    if (_serviceState == ServiceState.Running || _serviceState == ServiceState.Starting)
                        _ = StopServiceAsync();
                    else
                        _ = StartServiceAsync();
                },
                RestoreFromTray,
                () => OpenToolbox(),
                () => _ = ExitWithoutPromptAsync());
            _trayMenuWindow = menu;
            menu.Closed += (_, __) => { if (ReferenceEquals(_trayMenuWindow, menu)) _trayMenuWindow = null; };

            try
            {
                var cursor = Forms.Cursor.Position;
                var screen = Forms.Screen.FromPoint(cursor);
                var scale = 1.0;
                try
                {
                    var dpi = VisualTreeHelper.GetDpi(this);
                    scale = Math.Max(0.1, dpi.DpiScaleX);
                }
                catch { }
                var area = screen.WorkingArea;
                var left = area.Left / scale;
                var top = area.Top / scale;
                var right = area.Right / scale;
                var bottom = area.Bottom / scale;
                var x = cursor.X / scale - 8;
                var y = cursor.Y / scale - 8;
                if (x + menu.Width > right) x = right - menu.Width;
                if (y + menu.Height > bottom) y = cursor.Y / scale - menu.Height + 8;
                x = Math.Max(left, x);
                y = Math.Max(top, y);
                menu.Left = x;
                menu.Top = y;
            }
            catch { }
            menu.Show();
            try { menu.Activate(); } catch { }
        }

        private void EnsureTrayIcon()
        {
            if (_trayIcon != null) return;
            try
            {
                Drawing.Icon icon;
                try
                {
                    var exe = Process.GetCurrentProcess().MainModule?.FileName;
                    icon = !string.IsNullOrEmpty(exe) && System.IO.File.Exists(exe)
                        ? Drawing.Icon.ExtractAssociatedIcon(exe) ?? Drawing.SystemIcons.Application
                        : Drawing.SystemIcons.Application;
                }
                catch
                {
                    icon = Drawing.SystemIcons.Application;
                }

                _trayIcon = new Forms.NotifyIcon
                {
                    Icon = icon,
                    Text = "星布谷地资源地图",
                    Visible = true
                };
                _trayIcon.DoubleClick += (_, __) => Dispatcher.InvokeAsync(RestoreFromTray);
                _trayIcon.MouseUp += (_, args) =>
                {
                    if (args.Button == Forms.MouseButtons.Right)
                        Dispatcher.InvokeAsync(ShowTrayMenu);
                };
            }
            catch (Exception ex)
            {
                AppendLog("创建系统托盘图标失败：" + ex.Message);
            }
        }

        private void DisposeTrayIcon()
        {
            try { _trayMenuWindow?.Close(); } catch { }
            try { if (_trayIcon != null) _trayIcon.Visible = false; } catch { }
            try { _trayIcon?.Dispose(); } catch { }
            _trayIcon = null;
            _trayMenuWindow = null;
        }

        private async void PrimaryButton_Click(object sender, RoutedEventArgs e)
        {
            if (_busy) return;
            if (_serviceState == ServiceState.Running)
            {
                OpenUrl(BaseUrl + "/");
                return;
            }
            await StartServiceAsync();
        }

        private async void StopButton_Click(object sender, RoutedEventArgs e) => await StopServiceAsync();

        private void RetryGame_Click(object sender, RoutedEventArgs e) => UpdateGameStatus();

        private void AnnouncementButton_Click(object sender, RoutedEventArgs e)
        {
            ShowAnnouncement();
        }

        private void ToolboxButton_Click(object sender, RoutedEventArgs e) => OpenToolbox();

        private void OpenToolbox()
        {
            if (_toolbox != null)
            {
                try { _toolbox.Activate(); } catch { }
                return;
            }
            var win = new ToolboxWindow(_root, OpenSettings);
            _toolbox = win;
            var wasMinimized = WindowState == WindowState.Minimized;
            win.Closed += (_, __) =>
            {
                _toolbox = null;
                // Closing the toolbox must not minimize the main launcher. Restore it
                // if the owned-window activation path changed its state.
                if (!wasMinimized && WindowState == WindowState.Minimized)
                {
                    WindowState = WindowState.Normal;
                    try { Activate(); } catch { }
                }
            };
            win.Show();
        }

        private void OpenSettings()
        {
            if (_settings != null)
            {
                try { _settings.Activate(); } catch { }
                return;
            }
            var win = new SettingsWindow(ShowAnnouncement, () => _ = CheckForUpdatesAsync(false), OpenHotkeySettings,
                OpenLogFile, () => _ = ExportDiagnosticsAsync());
            _settings = win;
            try
            {
                if (IsVisible) win.Owner = this;
                else if (_toolbox != null && _toolbox.IsVisible) win.Owner = _toolbox;
            }
            catch { }
            win.Closed += (_, __) => { _settings = null; };
            win.Show();
        }

        private void SourceButton_Click(object sender, RoutedEventArgs e) => OpenUrl(GithubUrl);

        private void DonateButton_Click(object sender, RoutedEventArgs e) => OpenUrl(AfdianUrl);

        private void OpenLogButton_Click(object sender, RoutedEventArgs e) => OpenLogFile();

        private async Task ExportDiagnosticsAsync()
        {
            try
            {
                string statusJson = "";
                try
                {
                    using var resp = await _http.GetAsync(BaseUrl + "/api/snapshot/status");
                    if (resp.IsSuccessStatusCode) statusJson = await resp.Content.ReadAsStringAsync();
                }
                catch { }
                var path = await Task.Run(() => DiagnosticsExport.Export(_root, statusJson));
                AppendLog("完整日志已导出：" + path);
                Process.Start(new ProcessStartInfo("explorer.exe", "/select,\"" + path + "\"")
                {
                    UseShellExecute = true
                });
            }
            catch (Exception ex)
            {
                AppendLog("导出完整日志失败：" + ex);
                MessageBox.Show(this, "导出完整日志失败：\n" + ex.Message, "完整日志", MessageBoxButton.OK, MessageBoxImage.Warning);
            }
        }

        private void OpenLogFile()
        {
            var path = Path.Combine(_root, "state", "launcher.log");
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(path)!);
                if (!File.Exists(path))
                    File.WriteAllText(path, $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss}] 日志文件已创建。{Environment.NewLine}");
                Process.Start(new ProcessStartInfo
                {
                    FileName = "notepad.exe",
                    Arguments = "\"" + path + "\"",
                    UseShellExecute = false
                });
            }
            catch (Exception ex)
            {
                AppendLog("打开日志失败：" + ex.Message);
                MessageBox.Show(this, "无法打开日志：" + ex.Message + "\n\n日志位置：" + path,
                    "资源地图", MessageBoxButton.OK, MessageBoxImage.Information);
            }
        }

        private void OpenUrl(string url)
        {
            try
            {
                Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
            }
            catch (Exception ex)
            {
                ShowError("无法打开链接：" + ex.Message);
            }
        }

        private void ShowError(string message) => MessageBox.Show(this, message, "资源地图", MessageBoxButton.OK, MessageBoxImage.Warning);

        private void UpdateGameStatus()
        {
            var found = false;
            try
            {
                var processes = Process.GetProcessesByName("PetitPlanet");
                found = processes.Length > 0;
                foreach (var p in processes) p.Dispose();
            }
            catch { }

            if (!found)
            {
                // Some elevated/game processes can be filtered by the managed
                // process helper. Toolhelp32 and tasklist are low-level fallbacks.
                found = IsGameRunningByToolhelp() || IsGameRunningByTasklist() || IsGameWindowPresent();
            }

            if (_lastGameFound != found)
            {
                _lastGameFound = found;
                AppendLog(found ? "检测到游戏进程 PetitPlanet.exe" : "未检测到游戏进程 PetitPlanet.exe");
            }

            GameTitle.Text = found ? "已检测到游戏" : "未检测到游戏";
            GameSub.Text = found ? "PetitPlanet.exe · 进程运行中" : "请启动 PetitPlanet.exe 并进入岛屿";
            GameDot.Fill = Brush(found ? "#6E9B47" : "#C08A3E");
        }

        private static bool IsGameRunningByToolhelp()
        {
            IntPtr snap = IntPtr.Zero;
            try
            {
                snap = CreateToolhelp32Snapshot(0x00000002, 0);
                if (snap == IntPtr.Zero || snap == new IntPtr(-1)) return false;
                var entry = new PROCESSENTRY32 { dwSize = (uint)Marshal.SizeOf(typeof(PROCESSENTRY32)) };
                if (!Process32First(snap, ref entry)) return false;
                do
                {
                    if (string.Equals(entry.szExeFile, "PetitPlanet.exe", StringComparison.OrdinalIgnoreCase))
                        return true;
                } while (Process32Next(snap, ref entry));
            }
            catch { }
            finally
            {
                if (snap != IntPtr.Zero && snap != new IntPtr(-1)) CloseHandle(snap);
            }
            return false;
        }

        private static bool IsGameWindowPresent()
        {
            try
            {
                return FindWindow(null, "星布谷地") != IntPtr.Zero;
            }
            catch { return false; }
        }

        private static bool IsGameRunningByTasklist()
        {
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = "tasklist.exe",
                    Arguments = "/FI \"IMAGENAME eq PetitPlanet.exe\" /FO CSV /NH",
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true
                };
                using (var p = Process.Start(psi))
                {
                    if (p == null) return false;
                    var text = p.StandardOutput.ReadToEnd();
                    p.WaitForExit(1800);
                    return text.IndexOf("PetitPlanet.exe", StringComparison.OrdinalIgnoreCase) >= 0;
                }
            }
            catch { return false; }
        }

        private void OnThemeChanged()
        {
            Dispatcher.BeginInvoke(new Action(() =>
            {
                UpdateThemeButton();
                // Codex/recipe windows rebuild their code-created cards when
                // the theme changes. Detail rows are tiny and recreated on open,
                // so close just that popup if it is currently visible.
                foreach (var w in Application.Current.Windows.Cast<Window>()
                    .Where(w => w is DetailWindow).ToList())
                {
                    try { w.Close(); } catch { }
                }
                SetState(_serviceState);
            }));
        }

        private void UpdateThemeButton()
        {
            if (ThemeSwitch == null) return;
            _syncingTheme = true;
            try
            {
                ThemeSwitch.IsChecked = ThemeManager.IsDark;
                ThemeSwitch.ToolTip = ThemeManager.IsDark ? "切换到浅色模式" : "切换到深色模式";
            }
            finally { _syncingTheme = false; }
        }

        private void ThemeSwitch_Changed(object sender, RoutedEventArgs e)
        {
            if (_syncingTheme) return;
            ThemeManager.SetTheme(ThemeSwitch.IsChecked == true);
        }

        private async void Timer_Tick(object? sender, EventArgs e)
        {
            ThemeManager.SyncFromDisk();
            UpdateThemeButton();
            UpdateGameStatus();
            if (_busy) return;
            var healthy = await IsHealthyAsync();
            if (healthy && _serviceState == ServiceState.Running)
                await CheckCaptureErrorAsync();
            if (healthy && _serviceState != ServiceState.Running)
            {
                if (_serviceState == ServiceState.Starting) return;
                SetState(ServiceState.Running);
            }
            else if (!healthy && _serviceState == ServiceState.Running)
            {
                DisposeServerProcess();
                SetState(ServiceState.Stopped);
            }
        }

        private async Task<bool> IsHealthyAsync()
        {
            try
            {
                using (var resp = await _http.GetAsync(BaseUrl + "/api/snapshot/status"))
                    return resp.IsSuccessStatusCode;
            }
            catch { return false; }
        }

        private bool ConfirmStartupWarning()
        {
            if (_startupWarningOpen) return false;
            _startupWarningOpen = true;
            try
            {
                var win = new StartupWarningWindow();
                if (IsVisible) win.Owner = this;
                return win.ShowDialog() == true;
            }
            finally
            {
                _startupWarningOpen = false;
            }
        }

        private async Task StartServiceAsync()
        {
            if (_busy || _serviceState == ServiceState.Running) return;
            if (!ConfirmStartupWarning()) return;
            _busy = true;
            SetState(ServiceState.Starting);

            try
            {
                if (await IsHealthyAsync())
                {
                    _busy = false;
                    SetState(ServiceState.Running);
                    return;
                }

                if (!CheckInstallComplete())
                {
                    _busy = false;
                    return;
                }

                var python = FindPython();
                if (python != "python.exe" && !File.Exists(python))
                {
                    throw new FileNotFoundException("找不到内置 Python 运行时：" + python);
                }

                DisposeServerProcess();
                var psi = new ProcessStartInfo
                {
                    FileName = python,
                    Arguments = "-X utf8 snapshot_server.py 8791",
                    WorkingDirectory = _root,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    StandardOutputEncoding = new UTF8Encoding(false),
                    StandardErrorEncoding = new UTF8Encoding(false)
                };
                psi.EnvironmentVariables["PYTHONUTF8"] = "1";
                psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";

                var process = new Process { StartInfo = psi, EnableRaisingEvents = true };
                AppendLog("启动本地服务：" + python + " -X utf8 snapshot_server.py 8791");
                process.OutputDataReceived += (_, args) => { if (args.Data != null) AppendLog("PY " + args.Data); };
                process.ErrorDataReceived += (_, args) => { if (args.Data != null) AppendLog("PY-ERR " + args.Data); };
                process.Start();
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
                _serverProcess = process;
            }
            catch (Exception ex)
            {
                AppendLog("启动失败：" + ex.Message);
                _busy = false;
                DisposeServerProcess();
                SetState(ServiceState.Failed);
                return;
            }

            var healthy = false;
            for (var i = 0; i < 60; i++)
            {
                await Task.Delay(200);
                if (await IsHealthyAsync()) { healthy = true; break; }
                if (_serverProcess != null && _serverProcess.HasExited) break;
            }
            _busy = false;
            if (healthy)
            {
                AppendLog("本地服务已就绪");
                SetState(ServiceState.Running);
            }
            else
            {
                AppendLog("服务启动失败：请检查 8791 端口是否被占用，或查看 state/launcher.log。");
                SetState(ServiceState.Failed);
            }
        }

        private async Task StopServiceAsync(bool force = false)
        {
            if (_busy)
            {
                if (!force) return;
                for (var i = 0; i < 70 && _busy; i++) await Task.Delay(150);
            }

            if (_serviceState == ServiceState.Stopped && _serverProcess == null) return;
            _busy = true;
            SetState(ServiceState.Stopping);
            DisposeOverlayWindow();

            try
            {
                using (var req = new HttpRequestMessage(HttpMethod.Post, BaseUrl + "/api/shutdown"))
                {
                    req.Headers.Add("X-PetitPlanet-Action", "1");
                req.Headers.Add("X-PetitPlanet-Stop", "1");
                    using (var resp = await _http.SendAsync(req)) { }
                }
            }
            catch { }

            for (var i = 0; i < 15; i++)
            {
                await Task.Delay(150);
                if (!await IsHealthyAsync()) break;
            }

            try
            {
                if (_serverProcess != null)
                {
                    if (!_serverProcess.HasExited && !_serverProcess.WaitForExit(1200))
                        KillProcessTree(_serverProcess);
                }
            }
            catch { }
            DisposeServerProcess();
            _busy = false;
            SetState(ServiceState.Stopped);
        }

        private static void KillProcessTree(Process process)
        {
            if (process == null) return;
            try
            {
                if (!process.HasExited)
                {
                    using (var killer = Process.Start(new ProcessStartInfo("taskkill",
                               "/PID " + process.Id + " /T /F")
                           { UseShellExecute = false, CreateNoWindow = true }))
                    {
                        try { killer?.WaitForExit(1500); } catch { }
                    }
                }
            }
            catch { }
            try { if (!process.HasExited) process.Kill(); } catch { }
        }

        private void DisposeServerProcess()
        {
            try
            {
                if (_serverProcess != null)
                {
                    KillProcessTree(_serverProcess);
                    _serverProcess.Dispose();
                }
            }
            catch { }
            _serverProcess = null;
        }

        private async Task RequestExitAsync()
        {
            if (_exiting) return;
            var shouldStop = _serviceState != ServiceState.Stopped || _serverProcess != null;
            if (shouldStop)
            {
                var result = MessageBox.Show(this,
                    "退出软件会停止本地地图服务，浏览器中的地图页面将失效。\n\n确定退出吗？",
                    "退出星布谷地资源地图", MessageBoxButton.YesNo, MessageBoxImage.Question);
                if (result != MessageBoxResult.Yes) return;
            }
            await ExitWithoutPromptAsync();
        }

        private async Task ExitWithoutPromptAsync()
        {
            if (_exiting) return;
            _exiting = true;
            try
            {
                if (_serviceState != ServiceState.Stopped || _serverProcess != null)
                    await StopServiceAsync(force: true);
                foreach (var window in Application.Current.Windows.Cast<Window>().Where(w => !ReferenceEquals(w, this)).ToList())
                {
                    try { window.Close(); } catch { }
                }
                _allowClose = true;
                Close();
            }
            catch
            {
                _allowClose = true;
                Close();
            }
        }

        private void SetState(ServiceState state)
        {
            _serviceState = state;
            switch (state)
            {
                case ServiceState.Stopped:
                    StatusText.Text = "已停止";
                    StatusDot.Fill = Brush("#A38F70");
                    StatusPill.Background = Brush("#F5EEDF");
                    StatusPill.BorderBrush = Brush("#E4D5BA");
                    StatusText.Foreground = Brush("#8C7A5D");
                    PrimaryLabel.Text = "启动服务";
                    PrimaryIconOpen.Visibility = Visibility.Collapsed;
                    PrimaryIconPlay.Visibility = Visibility.Visible;
                    PrimaryButton.IsEnabled = true;
                    StopButton.Visibility = Visibility.Collapsed;
                    ServiceHint.Text = "点击启动本地服务，然后打开地图。";
                    break;
                case ServiceState.Starting:
                    StatusText.Text = "正在启动…";
                    StatusDot.Fill = Brush("#D5A947");
                    StatusPill.Background = Brush("#FFF5DF");
                    StatusPill.BorderBrush = Brush("#EAD5A5");
                    StatusText.Foreground = Brush("#8B6A2C");
                    PrimaryLabel.Text = "正在启动…";
                    PrimaryIconOpen.Visibility = Visibility.Collapsed;
                    PrimaryIconPlay.Visibility = Visibility.Collapsed;
                    PrimaryButton.IsEnabled = false;
                    StopButton.Visibility = Visibility.Collapsed;
                    ServiceHint.Text = "正在启动本地服务，请稍候…";
                    break;
                case ServiceState.Running:
                    StatusText.Text = "服务运行中";
                    StatusDot.Fill = Brush("#6E9B47");
                    StatusPill.Background = Brush("#EDF4E2");
                    StatusPill.BorderBrush = Brush("#CBDCA9");
                    StatusText.Foreground = Brush("#4F7339");
                    PrimaryLabel.Text = "打开资源地图";
                    PrimaryIconOpen.Visibility = Visibility.Visible;
                    PrimaryIconPlay.Visibility = Visibility.Collapsed;
                    PrimaryButton.IsEnabled = true;
                    StopButton.Visibility = Visibility.Visible;
                    ServiceHint.Text = "点击后使用默认浏览器打开地图；关闭网页不会停止后台服务。";
                    break;
                case ServiceState.Stopping:
                    StatusText.Text = "正在停止…";
                    StatusDot.Fill = Brush("#D5A947");
                    StatusPill.Background = Brush("#FFF5DF");
                    StatusPill.BorderBrush = Brush("#EAD5A5");
                    StatusText.Foreground = Brush("#8B6A2C");
                    PrimaryLabel.Text = "正在停止…";
                    PrimaryIconOpen.Visibility = Visibility.Collapsed;
                    PrimaryIconPlay.Visibility = Visibility.Collapsed;
                    PrimaryButton.IsEnabled = false;
                    StopButton.Visibility = Visibility.Collapsed;
                    ServiceHint.Text = "正在停止本地服务，请稍候…";
                    break;
                case ServiceState.Failed:
                    StatusText.Text = "启动失败";
                    StatusDot.Fill = Brush("#C15B45");
                    StatusPill.Background = Brush("#FFF0EA");
                    StatusPill.BorderBrush = Brush("#EFC5B7");
                    StatusText.Foreground = Brush("#A34B37");
                    PrimaryLabel.Text = "重新启动";
                    PrimaryIconOpen.Visibility = Visibility.Collapsed;
                    PrimaryIconPlay.Visibility = Visibility.Visible;
                    PrimaryButton.IsEnabled = true;
                    StopButton.Visibility = Visibility.Collapsed;
                    ServiceHint.Text = "服务启动失败。请检查 state\\launcher.log，或确认 8791 端口未被占用。";
                    break;
            }
            UpdateProfileControls();
            UpdateOverlayUI();
        }

        private static SolidColorBrush Brush(string hex)
        {
            return ThemeManager.Brush(hex);
        }

        private void AppendLog(string line)
        {
            try
            {
                lock (_logLock)
                {
                    var dir = Path.Combine(_root, "state");
                    Directory.CreateDirectory(dir);
                    var path = Path.Combine(dir, "launcher.log");
                    // Keep the log small enough to read: only the latest part is kept.
                    if (File.Exists(path) && new FileInfo(path).Length > 2_000_000)
                    {
                        var lines = File.ReadAllLines(path);
                        File.WriteAllLines(path, lines.Skip(Math.Max(0, lines.Length - 3000)));
                    }
                    File.AppendAllText(path,
                        $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss}] {line}{Environment.NewLine}");
                }
            }
            catch { }
        }
    }
}

namespace ResourceMapLauncher
{
    [DataContract]
    public class AutoStatusDto
    {
        [DataMember(Name = "ok")] public bool ok { get; set; }
        [DataMember(Name = "on")] public bool on { get; set; }
        [DataMember(Name = "interval")] public double interval { get; set; }
        [DataMember(Name = "capturing")] public bool capturing { get; set; }
        [DataMember(Name = "last_capture")] public double? last_capture { get; set; }
    }
}

namespace ResourceMapLauncher
{
    [DataContract]
    public class SnapshotStatusDto
    {
        [DataMember(Name = "ok")] public bool ok { get; set; }
        [DataMember(Name = "last_error")] public string? last_error { get; set; }
        [DataMember(Name = "last_error_kind")] public string? last_error_kind { get; set; }
        [DataMember(Name = "last_capture")] public double? last_capture { get; set; }
        [DataMember(Name = "capturing")] public bool capturing { get; set; }
    }
}
