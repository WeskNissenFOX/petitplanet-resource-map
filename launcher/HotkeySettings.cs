using System;
using System.Collections.Generic;
using System.Runtime.Serialization;
using System.Windows.Input;

namespace ResourceMapLauncher
{
    [DataContract]
    public class HotkeySettings
    {
        [DataMember(Name = "capture")] public string capture { get; set; } = "Ctrl+Shift+F8";
        [DataMember(Name = "toggleAuto")] public string toggleAuto { get; set; } = "Ctrl+Shift+F9";
        [DataMember(Name = "toggleOverlay")] public string? toggleOverlay { get; set; } = "Alt+M";
        [DataMember(Name = "toggleOverlayLock")] public string? toggleOverlayLock { get; set; } = "Alt+L";
        [DataMember(Name = "toggleOverlayMode")] public string? toggleOverlayMode { get; set; } = "Alt+N";
        [DataMember(Name = "cycleOverlayStyle")] public string? cycleOverlayStyle { get; set; } = "Alt+B";
    }

    public static class HotkeyUtil
    {
        public const uint MOD_ALT = 0x0001;
        public const uint MOD_CONTROL = 0x0002;
        public const uint MOD_SHIFT = 0x0004;
        public const uint MOD_WIN = 0x0008;
        public const uint MOD_NOREPEAT = 0x4000;

        private static readonly Dictionary<string, Key> KeyAliases =
            new Dictionary<string, Key>(StringComparer.OrdinalIgnoreCase)
            {
                ["SPACE"] = Key.Space, ["TAB"] = Key.Tab, ["ENTER"] = Key.Enter,
                ["RETURN"] = Key.Enter, ["ESC"] = Key.Escape, ["ESCAPE"] = Key.Escape,
                ["BACKSPACE"] = Key.Back, ["DELETE"] = Key.Delete, ["DEL"] = Key.Delete,
                ["INSERT"] = Key.Insert, ["INS"] = Key.Insert, ["HOME"] = Key.Home,
                ["END"] = Key.End, ["PAGEUP"] = Key.PageUp, ["PGUP"] = Key.PageUp,
                ["PAGEDOWN"] = Key.PageDown, ["PGDN"] = Key.PageDown,
                ["UP"] = Key.Up, ["DOWN"] = Key.Down, ["LEFT"] = Key.Left, ["RIGHT"] = Key.Right,
                ["-"] = Key.OemMinus, ["="] = Key.OemPlus, [","] = Key.OemComma,
                ["."] = Key.OemPeriod, ["/"] = Key.OemQuestion, [";"] = Key.OemSemicolon,
                ["'"] = Key.OemQuotes, ["["] = Key.OemOpenBrackets, ["]"] = Key.OemCloseBrackets,
                ["\\"] = Key.OemPipe, ["`"] = Key.OemTilde
            };

        public static string KeyName(Key key)
        {
            if (key >= Key.D0 && key <= Key.D9) return ((int)(key - Key.D0)).ToString();
            if (key >= Key.F1 && key <= Key.F12) return key.ToString();
            if (key >= Key.NumPad0 && key <= Key.NumPad9) return "Num" + ((int)(key - Key.NumPad0));
            switch (key)
            {
                case Key.Escape: return "Esc";
                case Key.Back: return "Backspace";
                case Key.Enter: return "Enter";
                case Key.Space: return "Space";
                case Key.PageUp: return "PageUp";
                case Key.PageDown: return "PageDown";
                case Key.OemMinus: return "-";
                case Key.OemPlus: return "=";
                case Key.OemComma: return ",";
                case Key.OemPeriod: return ".";
                case Key.OemQuestion: return "/";
                case Key.OemSemicolon: return ";";
                case Key.OemQuotes: return "'";
                case Key.OemOpenBrackets: return "[";
                case Key.OemCloseBrackets: return "]";
                case Key.OemPipe: return "\\";
                case Key.OemTilde: return "`";
                default: return key.ToString();
            }
        }

        public static string Describe(Key key, ModifierKeys modifiers)
        {
            var parts = new List<string>();
            if ((modifiers & ModifierKeys.Control) != 0) parts.Add("Ctrl");
            if ((modifiers & ModifierKeys.Alt) != 0) parts.Add("Alt");
            if ((modifiers & ModifierKeys.Shift) != 0) parts.Add("Shift");
            if ((modifiers & ModifierKeys.Windows) != 0) parts.Add("Win");
            parts.Add(KeyName(key));
            return string.Join("+", parts);
        }

        public static bool IsModifierKey(Key key)
        {
            switch (key)
            {
                case Key.LeftCtrl: case Key.RightCtrl:
                case Key.LeftAlt: case Key.RightAlt:
                case Key.LeftShift: case Key.RightShift:
                case Key.LWin: case Key.RWin:
                case Key.System: case Key.ImeProcessed: case Key.DeadCharProcessed:
                    return true;
                default: return false;
            }
        }

        public static bool TryParse(string? text, out uint modifiers, out uint vk, out string normalized)
        {
            modifiers = 0; vk = 0; normalized = "";
            if (string.IsNullOrWhiteSpace(text)) return false;
            var raw = text!.Trim().Split(new[] { '+' }, StringSplitOptions.RemoveEmptyEntries);
            for (int i = 0; i < raw.Length; i++) raw[i] = raw[i].Trim();
            if (raw.Length < 1) return false;
            Key key = Key.None;
            for (int i = 0; i < raw.Length; i++)
            {
                var token = raw[i];
                bool last = i == raw.Length - 1;
                if (!last)
                {
                    switch (token.ToLowerInvariant())
                    {
                        case "ctrl": case "control": modifiers |= MOD_CONTROL; break;
                        case "alt": modifiers |= MOD_ALT; break;
                        case "shift": modifiers |= MOD_SHIFT; break;
                        case "win": case "windows": case "meta": modifiers |= MOD_WIN; break;
                        default: return false;
                    }
                    continue;
                }
                if (!TryParseKey(token, out key)) return false;
            }
            if (key == Key.None) return false;
            // A bare F1-F24 is safe to register globally; bare letters would
            // steal normal typing from the game, so those require a modifier.
            if (modifiers == 0 && !(key >= Key.F1 && key <= Key.F12)) return false;
            vk = (uint)KeyInterop.VirtualKeyFromKey(key);
            if (vk == 0) return false;
            var normalizedParts = new List<string>();
            if ((modifiers & MOD_CONTROL) != 0) normalizedParts.Add("Ctrl");
            if ((modifiers & MOD_ALT) != 0) normalizedParts.Add("Alt");
            if ((modifiers & MOD_SHIFT) != 0) normalizedParts.Add("Shift");
            if ((modifiers & MOD_WIN) != 0) normalizedParts.Add("Win");
            normalizedParts.Add(KeyName(key));
            normalized = string.Join("+", normalizedParts);
            return true;
        }

        private static bool TryParseKey(string token, out Key key)
        {
            key = Key.None;
            if (KeyAliases.TryGetValue(token, out key)) return true;
            if (token.Length == 1)
            {
                char c = char.ToUpperInvariant(token[0]);
                if (c >= 'A' && c <= 'Z') { key = Key.A + (c - 'A'); return true; }
                if (c >= '0' && c <= '9') { key = Key.D0 + (c - '0'); return true; }
            }
            if (Enum.TryParse<Key>(token, true, out key) && key != Key.None)
            {
                if (key >= Key.D0 && key <= Key.D9) return true;
                if (key >= Key.A && key <= Key.Z) return true;
                if (key >= Key.F1 && key <= Key.F12) return true;
                if (key >= Key.NumPad0 && key <= Key.NumPad9) return true;
                switch (key)
                {
                    case Key.Space: case Key.Tab: case Key.Enter: case Key.Escape:
                    case Key.Back: case Key.Delete: case Key.Insert: case Key.Home:
                    case Key.End: case Key.PageUp: case Key.PageDown:
                    case Key.Up: case Key.Down: case Key.Left: case Key.Right:
                    case Key.OemMinus: case Key.OemPlus: case Key.OemComma:
                    case Key.OemPeriod: case Key.OemQuestion: case Key.OemSemicolon:
                    case Key.OemQuotes: case Key.OemOpenBrackets: case Key.OemCloseBrackets:
                    case Key.OemPipe: case Key.OemTilde:
                        return true;
                }
            }
            key = Key.None;
            return false;
        }
    }
}
