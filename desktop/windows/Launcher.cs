using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class Launcher
{
    [STAThread]
    private static int Main(string[] args)
    {
        bool verify = args.Length == 1 && args[0] == "--verify";
        try
        {
            if (args.Length != 0 && !verify)
                throw new ArgumentException("Используйте RoadScope.exe или RoadScope.exe --verify.");

            string app = AppDomain.CurrentDomain.BaseDirectory;
            string data = Path.GetFullPath(Path.Combine(app, "..", "data"));
            string configuredPython = Environment.GetEnvironmentVariable("ROADSCOPE_PYTHON");
            string python = verify || String.IsNullOrWhiteSpace(configuredPython)
                ? Path.Combine(app, "runtime", "python.exe") : configuredPython;
            if (!Path.IsPathRooted(python) || !File.Exists(python))
                throw new FileNotFoundException("Укажите абсолютный путь к Python в ROADSCOPE_PYTHON.");

            string arguments = verify ? "-E -s -m scripts.verify_install" :
                "-E -s -m backend.app.server --desktop --data \"" + data + "\"";
            var options = new ProcessStartInfo(python, arguments)
            {
                WorkingDirectory = app,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardError = true,
                RedirectStandardOutput = verify
            };
            options.EnvironmentVariables["YOLO_CONFIG_DIR"] = Path.Combine(data, "ultralytics");
            options.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            options.StandardErrorEncoding = System.Text.Encoding.UTF8;
            using (var process = Process.Start(options))
            {
                string error = process.StandardError.ReadToEnd();
                if (verify)
                    Console.Write(process.StandardOutput.ReadToEnd());
                process.WaitForExit();
                if (process.ExitCode != 0 && !verify)
                    throw new InvalidOperationException(String.IsNullOrWhiteSpace(error)
                        ? "Локальный сервис завершился. Проверьте наличие Microsoft Edge." : error.Trim());
                return process.ExitCode;
            }
        }
        catch (Exception error)
        {
            if (verify)
                Console.Error.WriteLine(error.Message);
            else
                MessageBox.Show(error.Message, "RoadScope", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
