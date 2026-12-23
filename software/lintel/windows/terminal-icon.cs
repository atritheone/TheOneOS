// Render the original white mark for The One OS directly at the tab's physical size.
// Terminal does not need to pick an ICO frame or shrink a 2600px bitmap.
using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;

internal static class TerminalIcon {
    [DllImport("user32.dll")]
    static extern uint GetDpiForSystem();

    internal static readonly int Size = Math.Max(16, (int)Math.Round(16.0 * GetDpiForSystem() / 96.0));

    internal static void Render(string source, string destination) {
        using (var image = new Bitmap(source))
        using (var small = new Bitmap(Size, Size, PixelFormat.Format32bppArgb)) {
            int w = image.Width, h = image.Height;
            var data = image.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb);
            int stride = data.Stride;
            var pixels = new byte[stride * h];
            try { Marshal.Copy(data.Scan0, pixels, 0, pixels.Length); }
            finally { image.UnlockBits(data); }

            int left = w, top = h, right = 0, bottom = 0;
            for (int y = 0; y < h; ++y) {
                for (int x = 0; x < w; ++x) {
                    if (pixels[y * stride + x * 4 + 3] < 128) continue;
                    left = Math.Min(left, x);
                    top = Math.Min(top, y);
                    right = Math.Max(right, x + 1);
                    bottom = Math.Max(bottom, y + 1);
                }
            }
            int margin = Math.Max(1, (int)Math.Round(Size / 16.0));
            double scale = Math.Max(right - left, bottom - top) / (double)(Size - 2 * margin);
            double x0 = (left + right - Size * scale) / 2;
            double y0 = (top + bottom - Size * scale) / 2;
            if (scale <= 0) throw new InvalidOperationException("Empty icon for The One OS.");

            // Average coverage, not colour. The slightly softened coverage
            // filter suppresses steps in the diagonal ends and the inner ring.
            const int samples = 48;
            var weights = new double[samples];
            double total = 0;
            for (int k = 0; k < samples; ++k) {
                double t = (k + 0.5) * 2.5 / samples - 1.25;
                weights[k] = Math.Exp(-0.5 * t * t / (0.425 * 0.425));
                total += weights[k];
            }
            for (int y = 0; y < Size; ++y) {
                for (int x = 0; x < Size; ++x) {
                    double coverage = 0;
                    for (int j = 0; j < samples; ++j) {
                        int sy = (int)Math.Floor(y0 + (y - 0.75 + (j + 0.5) * 2.5 / samples) * scale);
                        if (sy < 0 || sy >= h) continue;
                        double line = 0;
                        for (int i = 0; i < samples; ++i) {
                            int sx = (int)Math.Floor(x0 + (x - 0.75 + (i + 0.5) * 2.5 / samples) * scale);
                            if (sx >= 0 && sx < w)
                                line += weights[i] * pixels[sy * stride + sx * 4 + 3];
                        }
                        coverage += weights[j] * line;
                    }
                    int alpha = (int)Math.Round(255 * Math.Pow(coverage / (total * total * 255), 0.92));
                    small.SetPixel(x, y, Color.FromArgb(alpha, 255, 255, 255));
                }
            }
            small.Save(destination, ImageFormat.Png);
        }
    }
}
