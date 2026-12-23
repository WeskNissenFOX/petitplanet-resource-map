using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace ResourceMapLauncher
{
    public partial class HotkeyWindow : Window
    {
        public HotkeySettings Result { get; private set; }

        public HotkeyWindow(HotkeySettings current)
        {
            InitializeComponent();
            WindowFrame.AddRoundedFrame(this, Root, "E_DCC9A7");
            CaptureBox.Text = current.capture ?? "";
            AutoBox.Text = current.toggleAuto ?? "";
            OverlayToggleBox.Text = current.toggleOverlay ?? "";
            OverlayLockBox.Text = current.toggleOverlayLock ?? "";
            OverlayModeBox.Text = current.toggleOverlayMode ?? "";
            OverlayStyleBox.Text = current.cycleOverlayStyle ?? "";
            Result = new HotkeySettings
            {
                capture = CaptureBox.Text,
                toggleAuto = AutoBox.Text,
                toggleOverlay = OverlayToggleBox.Text,
                toggleOverlayLock = OverlayLockBox.Text,
                toggleOverlayMode = OverlayModeBox.Text,
                cycleOverlayStyle = OverlayStyleBox.Text
            };
        }

        private void HotkeyBox_GotKeyboardFocus(object sender, KeyboardFocusChangedEventArgs e)
        {
            Hint.Text = "正在录制：请按下想要的组合键（Esc 取消，Backspace 清除）。";
        }

        private void HotkeyBox_LostKeyboardFocus(object sender, KeyboardFocusChangedEventArgs e)
        {
            Hint.Text = "";
        }

        private void CaptureBox_PreviewKeyDown(object sender, KeyEventArgs e) =>
            Record(CaptureBox, e);

        private void AutoBox_PreviewKeyDown(object sender, KeyEventArgs e) =>
            Record(AutoBox, e);

        private void OverlayToggleBox_PreviewKeyDown(object sender, KeyEventArgs e) =>
            Record(OverlayToggleBox, e);

        private void OverlayLockBox_PreviewKeyDown(object sender, KeyEventArgs e) =>
            Record(OverlayLockBox, e);

        private void OverlayModeBox_PreviewKeyDown(object sender, KeyEventArgs e) =>
            Record(OverlayModeBox, e);

        private void OverlayStyleBox_PreviewKeyDown(object sender, KeyEventArgs e) =>
            Record(OverlayStyleBox, e);

        private void Record(TextBox box, KeyEventArgs e)
        {
            var key = e.Key == Key.System ? e.SystemKey : e.Key;
            if (key == Key.ImeProcessed) return;
            if (HotkeyUtil.IsModifierKey(key))
            {
                e.Handled = true;
                return;
            }
            if (key == Key.Escape && Keyboard.Modifiers == ModifierKeys.None)
            {
                DialogResult = false;
                Close();
                e.Handled = true;
                return;
            }
            if (key == Key.Back && Keyboard.Modifiers == ModifierKeys.None)
            {
                box.Text = "";
                e.Handled = true;
                return;
            }
            var modifiers = Keyboard.Modifiers;
            if (modifiers == ModifierKeys.None && !(key >= Key.F1 && key <= Key.F12))
            {
                Hint.Text = "字母/数字/符号需要带 Ctrl / Alt / Shift / Win；F1–F12 可单独设置。";
                e.Handled = true;
                return;
            }
            var description = HotkeyUtil.Describe(key, modifiers);
            if (!HotkeyUtil.TryParse(description, out _, out _, out var normalized))
            {
                Hint.Text = "这个按键不支持，请换一个组合。";
                e.Handled = true;
                return;
            }
            box.Text = normalized;
            Hint.Text = "已记录：" + normalized;
            e.Handled = true;
        }

        private void ClearCapture_Click(object sender, RoutedEventArgs e)
        {
            CaptureBox.Text = "";
            CaptureBox.Focus();
        }

        private void ClearAuto_Click(object sender, RoutedEventArgs e)
        {
            AutoBox.Text = "";
            AutoBox.Focus();
        }

        private void ClearOverlayToggle_Click(object sender, RoutedEventArgs e)
        {
            OverlayToggleBox.Text = "";
            OverlayToggleBox.Focus();
        }

        private void ClearOverlayLock_Click(object sender, RoutedEventArgs e)
        {
            OverlayLockBox.Text = "";
            OverlayLockBox.Focus();
        }

        private void ClearOverlayMode_Click(object sender, RoutedEventArgs e)
        {
            OverlayModeBox.Text = "";
            OverlayModeBox.Focus();
        }

        private void ClearOverlayStyle_Click(object sender, RoutedEventArgs e)
        {
            OverlayStyleBox.Text = "";
            OverlayStyleBox.Focus();
        }

        private bool TryValidateBox(TextBox box, string label, out string normalized)
        {
            normalized = box.Text.Trim();
            if (string.IsNullOrEmpty(normalized)) return true;
            if (!HotkeyUtil.TryParse(normalized, out _, out _, out var parsed))
            {
                Hint.Text = "“" + label + "”的快捷键格式不正确。";
                return false;
            }
            normalized = parsed;
            return true;
        }

        private void Save_Click(object sender, RoutedEventArgs e)
        {
            if (!TryValidateBox(CaptureBox, "抓取一次", out var capture)) return;
            if (!TryValidateBox(AutoBox, "持续抓取", out var auto)) return;
            if (!TryValidateBox(OverlayToggleBox, "显示/隐藏遮罩层", out var ovToggle)) return;
            if (!TryValidateBox(OverlayLockBox, "锁定/解锁鼠标穿透", out var ovLock)) return;
            if (!TryValidateBox(OverlayModeBox, "切换全屏/小地图", out var ovMode)) return;
            if (!TryValidateBox(OverlayStyleBox, "切换遮罩透明样式", out var ovStyle)) return;

            var used = new System.Collections.Generic.HashSet<string>(System.StringComparer.OrdinalIgnoreCase);
            foreach (var v in new[] { capture, auto, ovToggle, ovLock, ovMode, ovStyle })
            {
                if (string.IsNullOrEmpty(v)) continue;
                if (!used.Add(v))
                {
                    Hint.Text = "存在重复快捷键（" + v + "），请为每个功能设置不同的组合键。";
                    return;
                }
            }

            Result = new HotkeySettings
            {
                capture = capture,
                toggleAuto = auto,
                toggleOverlay = ovToggle,
                toggleOverlayLock = ovLock,
                toggleOverlayMode = ovMode,
                cycleOverlayStyle = ovStyle
            };
            DialogResult = true;
            Close();
        }

        private void Window_SizeChanged(object sender, SizeChangedEventArgs e)
        {
            if (Root != null && Root.ActualWidth > 0 && Root.ActualHeight > 0)
                Root.Clip = new RectangleGeometry(new Rect(0, 0, Root.ActualWidth, Root.ActualHeight), 20, 20);
        }

        private void Cancel_Click(object sender, RoutedEventArgs e)
        {
            DialogResult = false;
            Close();
        }

        private void Header_MouseLeftButtonDown(object sender, MouseButtonEventArgs e)
        {
            if (e.LeftButton != MouseButtonState.Pressed) return;
            try { DragMove(); } catch { }
        }

        private void Window_KeyDown(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.Escape)
            {
                DialogResult = false;
                Close();
            }
        }
    }
}
