using System;
using System.ComponentModel;
using System.Windows;
using System.Windows.Input;
using System.Windows.Media;

namespace ResourceMapLauncher
{
    public partial class TrayMenuWindow : Window
    {
        private readonly Action _openMap;
        private readonly Action _toggleOverlay;
        private readonly Action _toggleOverlayLock;
        private readonly Action _toggleService;
        private readonly Action _showMain;
        private readonly Action _openToolbox;
        private readonly Action _exit;
        private bool _closing;

        public TrayMenuWindow(bool serviceRunning, bool busy, string statusText, bool overlayVisible, bool overlayLocked,
            Action openMap, Action toggleOverlay, Action toggleOverlayLock, Action toggleService, Action showMain, Action openToolbox, Action exit)
        {
            InitializeComponent();
            _openMap = openMap;
            _toggleOverlay = toggleOverlay;
            _toggleOverlayLock = toggleOverlayLock;
            _toggleService = toggleService;
            _showMain = showMain;
            _openToolbox = openToolbox;
            _exit = exit;
            Loaded += (_, __) => UpdateClip();

            OpenMapButton.IsEnabled = serviceRunning;
            OverlayButton.IsEnabled = serviceRunning;
            OverlayText.Text = overlayVisible ? "隐藏地图遮罩层" : "打开地图遮罩层";
            OverlayLockButton.IsEnabled = serviceRunning && overlayVisible;
            OverlayLockText.Text = overlayLocked ? "解锁遮罩交互" : "锁定鼠标穿透";
            OverlayLockIcon.Text = overlayLocked ? "\uE785" : "\uE72E";
            ServiceButton.IsEnabled = !busy;
            StatusText.Text = statusText;
            StatusDot.Background = serviceRunning
                ? new SolidColorBrush(Color.FromRgb(0x6F, 0x95, 0x50))
                : new SolidColorBrush(Color.FromRgb(0xA3, 0x8F, 0x70));
            if (serviceRunning)
            {
                ServiceText.Text = "停止服务";
                ServiceIcon.Text = "\uE71A";
            }
            else
            {
                ServiceText.Text = "开始服务";
                ServiceIcon.Text = "\uE768";
            }
        }

        private void Window_KeyDown(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.Escape && !_closing) Close();
        }

        private void Window_Deactivated(object sender, EventArgs e)
        {
            // Closing the popup from an item click raises Deactivated again while
            // WPF is already closing the window; calling Close twice throws.
            if (!_closing) Close();
        }

        protected override void OnClosing(CancelEventArgs e)
        {
            _closing = true;
            base.OnClosing(e);
        }

        private void Window_SizeChanged(object sender, SizeChangedEventArgs e) => UpdateClip();

        private void UpdateClip()
        {
            if (Root != null && Root.ActualWidth > 0 && Root.ActualHeight > 0)
                Root.Clip = new RectangleGeometry(new Rect(0, 0, Root.ActualWidth, Root.ActualHeight), 16, 16);
        }

        private void Invoke(Action action)
        {
            if (_closing) return;
            _closing = true;
            Close();
            if (action != null)
                Dispatcher.BeginInvoke(action);
        }

        private void OpenMap_Click(object sender, RoutedEventArgs e) => Invoke(_openMap);
        private void Overlay_Click(object sender, RoutedEventArgs e) => Invoke(_toggleOverlay);
        private void OverlayLock_Click(object sender, RoutedEventArgs e) => Invoke(_toggleOverlayLock);
        private void Service_Click(object sender, RoutedEventArgs e) => Invoke(_toggleService);
        private void Show_Click(object sender, RoutedEventArgs e) => Invoke(_showMain);
        private void Toolbox_Click(object sender, RoutedEventArgs e) => Invoke(_openToolbox);
        private void Exit_Click(object sender, RoutedEventArgs e) => Invoke(_exit);
    }
}
