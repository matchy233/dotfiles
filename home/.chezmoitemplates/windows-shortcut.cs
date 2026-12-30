using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;

public static class WindowsShortcut
{
    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    class ShellLink {}

    // SetPath follows the other 17 methods in the IShellLinkW vtable (ShObjIdl_core.h).
    [ComImport, Guid("000214F9-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IShellLinkW
    {
        void GetPath(IntPtr path, int length, IntPtr data, uint flags);
        void GetIDList(out IntPtr list);
        void SetIDList(IntPtr list);
        void GetDescription(IntPtr text, int length);
        void SetDescription(IntPtr text);
        void GetWorkingDirectory(IntPtr path, int length);
        void SetWorkingDirectory(IntPtr path);
        void GetArguments(IntPtr args, int length);
        void SetArguments(IntPtr args);
        void GetHotkey(out ushort key);
        void SetHotkey(ushort key);
        void GetShowCmd(out int command);
        void SetShowCmd(int command);
        void GetIconLocation(IntPtr path, int length, out int index);
        void SetIconLocation(IntPtr path, int index);
        void SetRelativePath(IntPtr path, uint reserved);
        void Resolve(IntPtr window, uint flags);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string path);
    }

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    struct PropertyKey
    {
        public Guid FormatId;
        public uint Id;
    }

    [StructLayout(LayoutKind.Explicit, Size = 24)]
    struct PropVariant
    {
        [FieldOffset(0)] public ushort Type;
        [FieldOffset(8), MarshalAs(UnmanagedType.LPWStr)] public string Value;
    }

    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPropertyStore
    {
        void GetCount(out uint count);
        void GetAt(uint index, out PropertyKey key);
        void GetValue(ref PropertyKey key, out PropVariant value);
        void SetValue(ref PropertyKey key, ref PropVariant value);
        void Commit();
    }

    public static void Save(string path, string target, string appId)
    {
        const int STGM_READWRITE = 2;
        var key = new PropertyKey { FormatId = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), Id = 5 };
        var value = new PropVariant { Type = (ushort)VarEnum.VT_LPWSTR, Value = appId };
        var link = (IPersistFile)new ShellLink();
        try
        {
            if (File.Exists(path)) link.Load(path, STGM_READWRITE);
            ((IShellLinkW)link).SetPath(target);
            ((IPropertyStore)link).SetValue(ref key, ref value);
            link.Save(path, true);
        }
        finally
        {
            Marshal.ReleaseComObject(link);
        }
    }
}
