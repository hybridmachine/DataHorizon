# Static analysis

clang-tidy and cppcheck examine the C++ code in `desktop/`, `tests/` and
`tools/`. They report findings and do not fail the build. CI does not run them.

## Install

| System | Command |
| --- | --- |
| macOS | `brew install llvm cppcheck` |
| Debian or Ubuntu | `sudo apt install clang-tidy cppcheck` |
| Windows | `winget install LLVM.LLVM Cppcheck.Cppcheck` |

The tools must be on `PATH`, except for Homebrew's LLVM, which is found where
Homebrew puts it. To use a different copy, set `CLANG_TIDY` or `CPPCHECK` to its
path. The setup was tested on macOS with clang-tidy 23.1.6 and cppcheck 2.23.0.
Other versions can report different findings.

## Run

[Configure the build](../design/development.md#build), then build a target:

```sh
cmake --build build --target static-analysis
```

Use the `clang-tidy` or `cppcheck` target to run one tool. The targets generate
Qt's moc output, but they do not compile the application.

On an 8-core Mac, cppcheck takes less than a minute and clang-tidy takes several
minutes. To check only the files that you changed, name them:

```sh
python3 tools/static_analysis.py --build build desktop/viewtab.cpp
```

Each path must match at least one `.cpp` file of the build. If one does not, the
script names it, runs no tool and returns 2. Headers cannot be named.

If you run the script before the first build, build the `autogen` target first.
Findings in a header appear when you check a `.cpp` file that includes it.

Each tool writes its findings to `build/static-analysis/clang-tidy.txt` or
`build/static-analysis/cppcheck.txt` and prints a count for each check. A new run
replaces the file, also when you name only some files.

The script returns 0 when the tools ran, also with findings. Add `--strict` to
return 1 when there are findings. It returns 2 when a tool is missing, a named
path matches no source or a tool could not analyze a file, because the results
are then incomplete.

Zero findings covers only the code in this build's configuration. `#ifdef`
branches for other systems and sources that the build leaves out are not
analyzed. A run without paths lists those sources. The Windows and Linux install
commands are untested.

The Visual Studio generator does not write the compile commands that the tools
need. On Windows, configure with Ninja.

## Change the checks

- `.clang-tidy` lists the clang-tidy checks. Editors that use clangd read it too.
- `.cppcheck-suppressions` lists the cppcheck checks that are off.

Do not use `clang-tidy --fix`. A copy can be deliberate. Before a
`std::function` parameter becomes a const reference, check that no caller passes
an object that can be destroyed or replaced during the call.

Some checks misread Qt code, or report style and not defects. These are off:

| Tool | Checks | Reason |
| --- | --- | --- |
| clang-tidy | `performance-use-std-move`, `performance-no-automatic-move` | Copying a Qt value type copies a pointer |
| clang-tidy | `bugprone-assignment-in-if-condition`, `bugprone-assignment-in-selection-statement` | Used on purpose in `QTRY_VERIFY`. The compiler still reports `if(a=b)` |
| clang-tidy | `bugprone-throwing-static-initialization` | Only running out of memory at startup can throw |
| clang-tidy | `bugprone-signed-bitwise` | Reports shifts by constants and Qt flags |
| clang-tidy | `bugprone-exception-escape` | Qt does not report errors with exceptions |
| clang-tidy | `bugprone-branch-clone` | The repeated branches are deliberate |
| clang-tidy | `performance-implicit-conversion-in-loop` | The normal way to loop over a `QJsonArray` |
| clang-tidy | `clang-diagnostic-variadic-macro-arguments-omitted` | Allowed in C++20 and by every compiler used here |
| cppcheck | `knownConditionTrueFalse`, `knownArgument`, `duplicateExpression`, `unreadVariable`, `redundantAssignment` | cppcheck does not know that slots, lambdas and event loops change values |
| cppcheck | `passedByValue`, `returnByReference` | clang-tidy does this better, with the Qt types excluded |
| cppcheck | `shadowFunction`, `shadowMember`, `constVariablePointer`, `constVariableReference`, `constParameterPointer`, `constParameterReference`, `functionStatic`, `variableScope`, `useInitializationList` | Style, not defects |
| cppcheck | `useStlAlgorithm` | A loop is often clearer than the algorithm |

`.clang-tidy` also leaves out some style checks, and sets these options:

- Widening is not reported for a product of constants.
- Narrowing from `qsizetype` or `size_type` is not reported. Qt sizes are 64-bit,
  but models and widgets take `int`.
- Copies of Qt types are not reported. The copy is cheap, and it also protects
  callbacks.

To accept one finding, put a comment on the line before it and give the reason.
For clang-tidy:

```cpp
// NOLINTNEXTLINE(bugprone-integer-division): whole pixels are intended
```

For cppcheck:

```cpp
// cppcheck-suppress memleak ; the Qt parent owns it
```
