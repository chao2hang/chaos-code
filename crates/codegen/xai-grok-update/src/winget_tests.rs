use super::*;

#[test]
fn winget_package_paths_are_matched_by_directory() {
    let matching = [
        r"C:\Users\alice\AppData\Local\Microsoft\WinGet\Packages\xAI.GrokBuild_Microsoft.Winget.Source_8wekyb3d8bbwe\grok.exe",
        r"C:\Program Files\WinGet\Packages\xAI.GrokBuild_Microsoft.Winget.Source_8wekyb3d8bbwe\grok.exe",
        r"c:\users\alice\appdata\local\microsoft\winget\packages\xai.grokbuild_microsoft.winget.source_8wekyb3d8bbwe\GROK.EXE",
        "C:/Users/alice/AppData/Local/Microsoft/WinGet/Packages/xAI.GrokBuild_Microsoft.Winget.Source_8wekyb3d8bbwe/grok.exe",
        r"\\?\C:\Users\alice\AppData\Local\Microsoft\WinGet\Packages\xAI.GrokBuild_Microsoft.Winget.Source_8wekyb3d8bbwe\grok.exe",
        r"\\fileserver\profiles\alice\AppData\Local\Microsoft\WinGet\Packages\xAI.GrokBuild_Microsoft.Winget.Source_8wekyb3d8bbwe\grok.exe",
        r"C:\Users\alice\AppData\Local\Microsoft\WinGet\Packages\xAI.GrokBuild_Microsoft.Winget.Source_8wekyb3d8bbwe\grok-1.0.40-windows-x86_64.exe",
    ];
    let non_matching = [
        r"C:\Users\alice\AppData\Local\Microsoft\WinGet\Links\grok.exe",
        r"C:\Users\alice\AppData\Local\Microsoft\WinGet\Packages\xAI.GrokBuild_\grok.exe",
        r"C:\Users\alice\AppData\Local\Microsoft\WinGet\Packages\xAI.GrokBuildTools_x\grok.exe",
        r"C:\Users\alice\AppData\Local\Microsoft\WinGet\Packages\xAI.GrokBuild.Preview_x\grok.exe",
        r"C:\Users\alice\AppData\Local\Microsoft\WinGet\Packages\xAI.GrokBuil€_x\grok.exe",
        r"C:\Users\alice\AppData\Local\Microsoft\WinGet\Cache\Packages\xAI.GrokBuild_x\grok.exe",
        r"C:\Users\alice\AppData\Local\Packages\WinGet\xAI.GrokBuild_x\grok.exe",
        r"D:\tools\grok\grok.exe",
    ];
    let is_match = |path: &&str| is_winget_package_path(Path::new(path));
    let false_negatives = matching.into_iter().filter(|path| !is_match(path));
    let false_positives = non_matching.into_iter().filter(is_match);
    let misclassified: Vec<&str> = false_negatives.chain(false_positives).collect();
    assert_eq!(Vec::<&str>::new(), misclassified);
}

#[cfg(unix)]
#[test]
fn non_utf8_path_still_matches() {
    use std::ffi::OsStr;
    use std::os::unix::ffi::OsStrExt;

    let bytes = b"/home/\xff/AppData/Local/Microsoft/WinGet/Packages/xAI.GrokBuild_x/grok";
    assert!(is_winget_package_path(Path::new(OsStr::from_bytes(bytes))));
}

#[test]
fn pinned_hand_off_forces_install_and_notes_ignored_channel() {
    let expected = "Chaos 是通过 WinGet 安装的，更新由 WinGet 管理。\n\
        WinGet 只发布 stable 通道，因此 alpha 通道对本次安装不生效。\n\
        请退出所有正在运行的 Chaos 会话（`chaos leader kill` 可停止后台 leader），然后运行：\n  \
        winget install --id xAI.GrokBuild -e --version 1.0.40 --force\n\
        如果 WinGet 是为所有用户安装的，请使用管理员终端。\n\
        新版本可能需要几天才会进入 WinGet。\
        如果 WinGet 还没有列出该版本，请稍后再试。\n";
    assert_eq!(expected, hand_off_message(Target::Exact("1.0.40"), "alpha"));
}

#[test]
fn stable_hand_off_upgrades_without_channel_note() {
    let message = hand_off_message(Target::Newest, "stable");
    assert!(
        message.contains(UPGRADE_COMMAND) && !message.contains("只发布 stable 通道"),
        "{message}"
    );
}

#[test]
fn reinstall_hand_off_forces_install_without_a_version() {
    let message = hand_off_message(Target::Reinstall, "");
    assert!(
        message.contains("\n  winget install --id xAI.GrokBuild -e --force\n"),
        "{message}"
    );
}
