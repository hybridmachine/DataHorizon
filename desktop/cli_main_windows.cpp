// SPDX-License-Identifier: GPL-3.0-only
// bin/datahorizon-cli.exe: runs the installed CLI with the Python of the installation, and no other.
#include <windows.h>
#include <filesystem>
#include <string>

namespace {
/// What Windows says when a DLL of Python is missing or damaged. Python itself cannot say anything then.
bool cannotLoad(DWORD code) {
    return code==0xC0000135 || code==0xC000007B || code==0xC0000139 || code==0xC0000142;
}

int fail(const char *message) {
    DWORD written=0;
    WriteFile(GetStdHandle(STD_ERROR_HANDLE),message,static_cast<DWORD>(lstrlenA(message)),&written,nullptr);
    return 127;
}

/// Everything after the program name, as the shell wrote it. Python then splits it by the same rules as for its own command line.
const wchar_t *argumentsOf(const wchar_t *line) {
    bool quoted=false;
    for(;*line && (quoted || (*line!=L' ' && *line!=L'\t'));++line)if(*line==L'"')quoted=!quoted;
    return line;
}
}

int wmain() {
    std::wstring buffer(32768,L'\0');
    const DWORD length=GetModuleFileNameW(nullptr,buffer.data(),static_cast<DWORD>(buffer.size()));
    if(length==0 || length>=buffer.size())return fail("Cannot locate the installed DataHorizon CLI.\n");
    buffer.resize(length);
    std::error_code error;
    const auto executable=std::filesystem::canonical(buffer,error);
    if(error)return fail("Cannot resolve the installed DataHorizon CLI.\n");
    const auto root=executable.parent_path().parent_path()/L"share"/L"datahorizon";
    const auto python=root/L"runtime"/L"python.exe",launcher=root/L"service"/L"datahorizon"/L"launch_cli.py";
    const char *incomplete="The installed Python runtime or service is incomplete. Install DataHorizon again.\n";
    if(!std::filesystem::is_regular_file(python,error) || !std::filesystem::is_regular_file(launcher,error))return fail(incomplete);
    // Without UTF-8 mode, Python would read and write pipes in the code page of the computer.
    std::wstring command=L"\""+python.wstring()+L"\" -I -B -X utf8 \""+launcher.wstring()+L"\""+argumentsOf(GetCommandLineW());
    // Python inherits this, so that a missing DLL ends it instead of opening a window that waits for somebody.
    SetErrorMode(GetErrorMode()|SEM_FAILCRITICALERRORS);
    // Python gets Ctrl+C from the console too. This program stays, so that the shell waits and gets its exit code.
    SetConsoleCtrlHandler([](DWORD event)->BOOL{return event==CTRL_C_EVENT || event==CTRL_BREAK_EVENT;},TRUE);
    // When this program is ended from outside, the CLI, its service and its workers end with it.
    const HANDLE job=CreateJobObjectW(nullptr,nullptr);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    limits.BasicLimitInformation.LimitFlags=JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if(job)SetInformationJobObject(job,JobObjectExtendedLimitInformation,&limits,sizeof limits);
    STARTUPINFOW startup{};startup.cb=sizeof startup;
    startup.dwFlags=STARTF_USESTDHANDLES;
    startup.hStdInput=GetStdHandle(STD_INPUT_HANDLE);startup.hStdOutput=GetStdHandle(STD_OUTPUT_HANDLE);startup.hStdError=GetStdHandle(STD_ERROR_HANDLE);
    for(const HANDLE stream:{startup.hStdInput,startup.hStdOutput,startup.hStdError})
        if(stream && stream!=INVALID_HANDLE_VALUE)SetHandleInformation(stream,HANDLE_FLAG_INHERIT,HANDLE_FLAG_INHERIT);
    PROCESS_INFORMATION process{};
    if(!CreateProcessW(python.c_str(),command.data(),nullptr,nullptr,TRUE,CREATE_SUSPENDED,nullptr,nullptr,&startup,&process))
        return fail("Cannot start the installed DataHorizon runtime.\n");
    if(job)AssignProcessToJobObject(job,process.hProcess);
    ResumeThread(process.hThread);
    WaitForSingleObject(process.hProcess,INFINITE);
    // The CLI has stopped its service. A program that the code of a user started may stay.
    limits.BasicLimitInformation.LimitFlags=0;
    if(job)SetInformationJobObject(job,JobObjectExtendedLimitInformation,&limits,sizeof limits);
    DWORD code=127;
    GetExitCodeProcess(process.hProcess,&code);
    return cannotLoad(code)?fail(incomplete):static_cast<int>(code);
}
