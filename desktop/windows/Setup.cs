using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

internal static class Setup
{
    private const string Marker = ".roadscope-release";

    [STAThread]
    private static int Main(string[] args)
    {
        AppContext.SetSwitch("Switch.System.IO.UseLegacyPathHandling", false);
        AppContext.SetSwitch("Switch.System.IO.BlockLongPaths", false);
        string root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "RoadScope");
        bool quiet = Array.IndexOf(args, "--quiet") >= 0;
        bool shortcut = true;
        try
        {
            for (int i = 0; i < args.Length; i++)
            {
                switch (args[i])
                {
                    case "--directory":
                        if (++i == args.Length || !Path.IsPathRooted(args[i]))
                            throw new ArgumentException("Для --directory укажите абсолютный путь.");
                        root = Path.GetFullPath(args[i]);
                        break;
                    case "--quiet":
                        break;
                    case "--no-shortcut":
                        shortcut = false;
                        break;
                    default:
                        throw new ArgumentException("Неизвестный параметр " + args[i]);
                }
            }
            if (!quiet && MessageBox.Show("Установить RoadScope в папку?\n\n" + root,
                "Установка RoadScope", MessageBoxButtons.OKCancel, MessageBoxIcon.Question) != DialogResult.OK)
                return 0;

            string executable = Install(root);
            if (shortcut)
                CreateShortcut(executable);
            if (!quiet && MessageBox.Show("RoadScope установлен. Открыть приложение?",
                "Установка RoadScope", MessageBoxButtons.YesNo, MessageBoxIcon.Information) == DialogResult.Yes)
                Process.Start(executable);
            return 0;
        }
        catch (Exception error)
        {
            if (quiet)
            {
                using (var log = new StreamWriter(Console.OpenStandardError(), new System.Text.UTF8Encoding(false)))
                    log.WriteLine(error);
            }
            else
                MessageBox.Show(error.Message, "Установка RoadScope", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    private static string Install(string root)
    {
        Directory.CreateDirectory(root);
        string app = Path.Combine(root, "app");
        string staged = Path.Combine(root, "s-" + Guid.NewGuid().ToString("N").Substring(0, 12));
        string backup = Path.Combine(root, "b-" + Guid.NewGuid().ToString("N").Substring(0, 12));
        using (var gate = new FileStream(Path.Combine(root, ".setup.lock"), FileMode.OpenOrCreate,
            FileAccess.ReadWrite, FileShare.None))
        {
            if (Directory.Exists(app) &&
                (((File.GetAttributes(app) & FileAttributes.ReparsePoint) != 0) || !File.Exists(Path.Combine(app, Marker))))
                throw new IOException("Папка app занята другой программой. Выберите отдельную папку для RoadScope.");
            try
            {
                using (Stream payload = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
                using (var archive = new ZipArchive(payload, ZipArchiveMode.Read))
                    archive.ExtractToDirectory(staged);
                if (!File.Exists(Path.Combine(staged, "RoadScope.exe")) ||
                    !File.Exists(Path.Combine(staged, "runtime", "python.exe")) ||
                    !File.Exists(Path.Combine(staged, "samdutse.pt")) ||
                    !File.Exists(Path.Combine(staged, "desktop", "ui", "index.html")))
                    throw new IOException("Файлы установки неполные.");
                File.WriteAllText(Path.Combine(staged, Marker), "RoadScope");
                if (Directory.Exists(app))
                    MoveDirectory(app, backup);
                try
                {
                    MoveDirectory(staged, app);
                }
                catch
                {
                    if (Directory.Exists(backup))
                        MoveDirectory(backup, app);
                    throw;
                }
                RemoveTemporary(backup);
                return Path.Combine(app, "RoadScope.exe");
            }
            finally
            {
                RemoveTemporary(staged);
            }
        }
    }

    private static void RemoveTemporary(string path)
    {
        try
        {
            if (Directory.Exists(path))
                Directory.Delete(path, true);
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    private static void MoveDirectory(string source, string destination)
    {
        for (int attempt = 0; ; attempt++)
        {
            try
            {
                Directory.Move(source, destination);
                return;
            }
            catch (Exception error)
            {
                if (!(error is IOException || error is UnauthorizedAccessException) ||
                    attempt >= 19 || !Directory.Exists(source) || Directory.Exists(destination))
                    throw;
                Thread.Sleep(300);
            }
        }
    }

    private static void CreateShortcut(string executable)
    {
        string start = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
        if (String.IsNullOrWhiteSpace(start))
            throw new IOException("Папка меню «Пуск» недоступна.");
        Type shell = Type.GetTypeFromProgID("WScript.Shell");
        if (shell == null)
            throw new IOException("Windows не удалось создать ярлык RoadScope.");
        dynamic shortcuts = Activator.CreateInstance(shell);
        dynamic shortcut = shortcuts.CreateShortcut(Path.Combine(start, "RoadScope.lnk"));
        shortcut.TargetPath = executable;
        shortcut.WorkingDirectory = Path.GetDirectoryName(executable);
        shortcut.Save();
    }
}
