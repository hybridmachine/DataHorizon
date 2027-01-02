cmake_minimum_required(VERSION 3.24)
if(CMAKE_HOST_APPLE AND NOT DEFINED CMAKE_OSX_DEPLOYMENT_TARGET)
    set(CMAKE_OSX_DEPLOYMENT_TARGET "15.0" CACHE STRING "Minimum macOS version for this preview tier")
endif()
project(DataHorizon VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
# clang-tidy and cppcheck read the compile commands. The autogen target makes
# the moc output that test sources include, without compiling anything.
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
set(CMAKE_GLOBAL_AUTOGEN_TARGET ON)
set(CMAKE_AUTOGEN_ORIGIN_DEPENDS OFF)
if(MSVC)
    add_compile_options(/W4 /utf-8)
else()
    add_compile_options(-Wall -Wextra -Wpedantic)
endif()
find_package(Qt6 6.8 REQUIRED COMPONENTS Widgets Network Svg Test)
find_package(Python3 3.11 REQUIRED COMPONENTS Interpreter)
set(DATAHORIZON_RUNTIME_ROOT "" CACHE PATH "Verified, staged relocatable Python runtime (macOS ARM64 or Windows x64)")
if(DATAHORIZON_RUNTIME_ROOT AND WIN32)
    # The staged manifest names the archive, so it also shows a runtime of another platform or an older pin.
    set(staged_runtime "")
    if(EXISTS "${DATAHORIZON_RUNTIME_ROOT}/DATAHORIZON-RUNTIME.json" AND EXISTS "${DATAHORIZON_RUNTIME_ROOT}/python.exe")
        file(READ "${DATAHORIZON_RUNTIME_ROOT}/DATAHORIZON-RUNTIME.json" staged_runtime)
        string(JSON staged_runtime ERROR_VARIABLE staged_runtime_error GET "${staged_runtime}" sha256)
    endif()
    file(READ packaging/runtime-windows-x64.json pinned_runtime)
    string(JSON pinned_runtime GET "${pinned_runtime}" sha256)
    if(NOT staged_runtime STREQUAL pinned_runtime)
        message(FATAL_ERROR "Stage the pinned Windows runtime first: tools/stage_runtime.py --platform windows-x64")
    endif()
elseif(DATAHORIZON_RUNTIME_ROOT)
    if(NOT APPLE OR NOT EXISTS "${DATAHORIZON_RUNTIME_ROOT}/DATAHORIZON-RUNTIME.json"
            OR NOT EXISTS "${DATAHORIZON_RUNTIME_ROOT}/bin/python3")
        message(FATAL_ERROR "Use tools/stage_runtime.py to stage the supported macOS runtime first. Linux has no bundled runtime yet")
    endif()
    file(READ packaging/sqlite/macos-arm64.json pinned_sqlite)
    string(JSON pinned_sqlite GET "${pinned_sqlite}" sqlite_version)
    set(staged_sqlite "")
    set(sqlite_folder "${DATAHORIZON_RUNTIME_ROOT}/lib/datahorizon-sqlite")
    if(EXISTS "${sqlite_folder}/_sqlite3.so" AND EXISTS "${sqlite_folder}/manifest.json"
            AND EXISTS "${DATAHORIZON_RUNTIME_ROOT}/lib/python3.13/sitecustomize.py")
        file(READ "${sqlite_folder}/manifest.json" staged_sqlite)
        string(JSON staged_sqlite ERROR_VARIABLE staged_sqlite_error GET "${staged_sqlite}" sqlite_version)
    endif()
    if(NOT staged_sqlite STREQUAL pinned_sqlite)
        message(FATAL_ERROR "The runtime was staged without SQLite ${pinned_sqlite}; stage it again with tools/stage_runtime.py")
    endif()
endif()
set(DATAHORIZON_PYTHON_EXECUTABLE "${Python3_EXECUTABLE}")
if(WIN32)
    # An explicitly supplied native path can contain C++ escape sequences
    # (notably \x in the x64 directory). Qt accepts forward-slash paths.
    string(REPLACE "\\" "/" DATAHORIZON_PYTHON_EXECUTABLE "${Python3_EXECUTABLE}")
endif()
set(DATAHORIZON_ABSOLUTE_INSTALL_PREFIX false)
if(IS_ABSOLUTE "${CMAKE_INSTALL_PREFIX}")
    set(DATAHORIZON_ABSOLUTE_INSTALL_PREFIX true)
endif()
configure_file(cmake/toolchain.json.in build-toolchain.json @ONLY)
execute_process(COMMAND git rev-parse HEAD WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
    OUTPUT_VARIABLE DATAHORIZON_SOURCE_COMMIT OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
if(NOT DATAHORIZON_SOURCE_COMMIT)
    set(DATAHORIZON_SOURCE_COMMIT "unversioned")
endif()
configure_file(cmake/source.json.in source.json @ONLY)
include(CTest)

add_library(datahorizon_desktop STATIC
    desktop/restclient.cpp desktop/restclient.h desktop/servicepaths.cpp desktop/servicepaths.h
    desktop/sheetmodel.cpp desktop/sheetmodel.h desktop/viewportcalculations.h
    desktop/sheetgeometry.cpp desktop/sheetgeometry.h
    desktop/sheetstyles.cpp desktop/sheetstyles.h
    desktop/sheettables.cpp desktop/sheettables.h
    desktop/cellpaint.cpp desktop/cellpaint.h
    desktop/datavalidation.cpp desktop/datavalidation.h
    desktop/conditionalformats.cpp
    desktop/viewdialogs.cpp desktop/viewdialogs.h desktop/viewchanges.cpp desktop/viewtabs.cpp desktop/viewtab.cpp desktop/viewtab.h desktop/sqlhighlighter.h
    desktop/cellattachments.cpp desktop/cellattachments.h
    desktop/mainwindow.cpp desktop/mainwindow.h desktop/frozentoprow.h desktop/conversionreportview.h desktop/englishplurals.h)
target_sources(datahorizon_desktop PRIVATE desktop/relationalworkbench.cpp desktop/relationalworkbench.h)
target_sources(datahorizon_desktop PRIVATE desktop/tablerecordeditor.cpp desktop/recordinputdialog.h)
target_sources(datahorizon_desktop PRIVATE desktop/tablerelationships.cpp)
target_sources(datahorizon_desktop PRIVATE desktop/chartlayer.cpp desktop/chartlayer.h)
target_sources(datahorizon_desktop PRIVATE desktop/chartspec.cpp desktop/chartspec.h)
target_sources(datahorizon_desktop PRIVATE desktop/chartpanel.cpp desktop/chartpanel.h)
target_sources(datahorizon_desktop PRIVATE desktop/chartsourcefield.cpp desktop/chartsourcefield.h)
target_sources(datahorizon_desktop PRIVATE desktop/queryworkbench.cpp desktop/queryworkbench.h)
target_sources(datahorizon_desktop PRIVATE desktop/querydefinitions.cpp desktop/queryviews.cpp desktop/relationalexport.h)
target_sources(datahorizon_desktop PRIVATE desktop/viewwizard.cpp desktop/viewwizard.h desktop/wizardsteps.cpp desktop/wizardsteps.h)
target_sources(datahorizon_desktop PRIVATE desktop/pythonworkspace.cpp desktop/pythonworkspace.h
    desktop/codeeditor.h desktop/pythonhighlighter.h desktop/macrodeclarationpanel.h desktop/namemanager.h
    desktop/codeapprovaldialog.h)
target_sources(datahorizon_desktop PRIVATE
    desktop/uiicons.cpp desktop/uiicons.h
    desktop/uitheme.cpp desktop/uitheme.h
    desktop/inlinebanner.cpp desktop/inlinebanner.h
    desktop/commandpalette.cpp desktop/commandpalette.h
    desktop/commandband.cpp desktop/commandband.h
    desktop/workbooknavigator.cpp desktop/workbooknavigator.h
    desktop/gridchrome.cpp desktop/gridchrome.h
    desktop/functionsignature.h desktop/excelkeys.h desktop/altgrletters.h desktop/textredokeys.h
    desktop/appsettings.cpp desktop/appsettings.h
    desktop/functionhelper.cpp desktop/functionhelper.h)
qt_add_resources(datahorizon_desktop modern_ui_icons
    PREFIX "/ui-icons"
    BASE desktop/icons/ui
    FILES
        desktop/icons/ui/approve.svg
        desktop/icons/ui/autosum.svg
        desktop/icons/ui/borders.svg
        desktop/icons/ui/calendar.svg
        desktop/icons/ui/chart_area.svg
        desktop/icons/ui/chart_bar.svg
        desktop/icons/ui/chart_col.svg
        desktop/icons/ui/chart_line.svg
        desktop/icons/ui/chart_pie.svg
        desktop/icons/ui/chart_scatter.svg
        desktop/icons/ui/clear.svg
        desktop/icons/ui/copy.svg
        desktop/icons/ui/cut.svg
        desktop/icons/ui/density.svg
        desktop/icons/ui/export_file.svg
        desktop/icons/ui/eye.svg
        desktop/icons/ui/fill_color.svg
        desktop/icons/ui/fill_series.svg
        desktop/icons/ui/fit_cols.svg
        desktop/icons/ui/freeze.svg
        desktop/icons/ui/fx.svg
        desktop/icons/ui/import_file.svg
        desktop/icons/ui/issues.svg
        desktop/icons/ui/jobs.svg
        desktop/icons/ui/merge_cells.svg
        desktop/icons/ui/names.svg
        desktop/icons/ui/new_book.svg
        desktop/icons/ui/open_book.svg
        desktop/icons/ui/painter.svg
        desktop/icons/ui/panels.svg
        desktop/icons/ui/paste.svg
        desktop/icons/ui/pick.svg
        desktop/icons/ui/portable.svg
        desktop/icons/ui/python.svg
        desktop/icons/ui/recalc.svg
        desktop/icons/ui/redo.svg
        desktop/icons/ui/relations.svg
        desktop/icons/ui/rows_cols.svg
        desktop/icons/ui/rules.svg
        desktop/icons/ui/run_macro.svg
        desktop/icons/ui/save.svg
        desktop/icons/ui/search.svg
        desktop/icons/ui/sheet.svg
        desktop/icons/ui/sort_filter.svg
        desktop/icons/ui/sql.svg
        desktop/icons/ui/stop.svg
        desktop/icons/ui/table.svg
        desktop/icons/ui/trace_dep.svg
        desktop/icons/ui/trace_prec.svg
        desktop/icons/ui/undo.svg
        desktop/icons/ui/unmerge_cells.svg
        desktop/icons/ui/wrap.svg)
target_link_libraries(datahorizon_desktop PUBLIC Qt6::Widgets Qt6::Network Qt6::Svg)
target_include_directories(datahorizon_desktop PUBLIC desktop)
target_compile_definitions(datahorizon_desktop PRIVATE
    DATAHORIZON_BUILD_DIR="${CMAKE_CURRENT_BINARY_DIR}"
    DATAHORIZON_BUILD_CONFIG="$<CONFIG>"
    DATAHORIZON_SERVICE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/service"
    DATAHORIZON_PYTHON="${DATAHORIZON_PYTHON_EXECUTABLE}")

qt_add_executable(DataHorizon WIN32 MACOSX_BUNDLE desktop/main.cpp)
target_link_libraries(DataHorizon PRIVATE datahorizon_desktop)
qt_add_resources(DataHorizon application_icon
    PREFIX "/icons"
    BASE desktop/icons
    FILES desktop/icons/datahorizon.png)
set_target_properties(DataHorizon PROPERTIES
    MACOSX_BUNDLE_GUI_IDENTIFIER org.datahorizon.preview
    MACOSX_BUNDLE_BUNDLE_NAME DataHorizon)
if(APPLE)
    target_sources(DataHorizon PRIVATE desktop/icons/datahorizon.icns)
    set_source_files_properties(desktop/icons/datahorizon.icns PROPERTIES
        MACOSX_PACKAGE_LOCATION Resources)
    set_target_properties(DataHorizon PROPERTIES
        MACOSX_BUNDLE_ICON_FILE datahorizon.icns)
    add_custom_command(TARGET DataHorizon POST_BUILD
        COMMAND "${CMAKE_COMMAND}" "-DAPP_BUNDLE=$<TARGET_BUNDLE_DIR:DataHorizon>"
            -P "${CMAKE_CURRENT_SOURCE_DIR}/cmake/SignDevelopmentBundle.cmake"
        VERBATIM)
    # Resource-only updates can avoid relinking. Verify the complete envelope
    # on ordinary builds too, rather than only launching the bare executable.
    add_custom_target(development_bundle_signature ALL
        COMMAND "${CMAKE_COMMAND}" "-DAPP_BUNDLE=$<TARGET_BUNDLE_DIR:DataHorizon>"
            -P "${CMAKE_CURRENT_SOURCE_DIR}/cmake/SignDevelopmentBundle.cmake"
        DEPENDS DataHorizon VERBATIM)
elseif(WIN32)
    enable_language(RC)
    target_sources(DataHorizon PRIVATE desktop/icons/datahorizon.rc)
    target_include_directories(DataHorizon PRIVATE desktop/icons)
endif()

if(BUILD_TESTING)
    if(APPLE)
        add_test(NAME development_bundle_signature COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/verify_development_bundle.py"
            --bundle "$<TARGET_BUNDLE_DIR:DataHorizon>"
            --script "${CMAKE_CURRENT_SOURCE_DIR}/cmake/SignDevelopmentBundle.cmake")
        set_tests_properties(development_bundle_signature PROPERTIES TIMEOUT 30)
    endif()
    add_executable(desktop_benchmark tests/benchmark_desktop.cpp)
    target_link_libraries(desktop_benchmark PRIVATE datahorizon_desktop Qt6::Test)
    if(WIN32)
        target_link_libraries(desktop_benchmark PRIVATE psapi)
    endif()
    add_executable(native_acceptance tests/native_acceptance.cpp)
    target_link_libraries(native_acceptance PRIVATE datahorizon_desktop Qt6::Test)
    add_executable(relational_desktop_benchmark tests/benchmark_relational_desktop.cpp)
    target_link_libraries(relational_desktop_benchmark PRIVATE datahorizon_desktop Qt6::Test)
    add_executable(relational_native_acceptance tests/relational_native_acceptance.cpp)
    target_link_libraries(relational_native_acceptance PRIVATE datahorizon_desktop Qt6::Test)
    add_executable(doc_screenshots tools/capture_doc_screenshots.cpp tools/capture_view_screenshots.cpp tests/view_bench.h)
    target_link_libraries(doc_screenshots PRIVATE datahorizon_desktop Qt6::Test)
    target_compile_definitions(doc_screenshots PRIVATE
        DATAHORIZON_SERVICE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/service"
        DATAHORIZON_PYTHON="${DATAHORIZON_PYTHON_EXECUTABLE}")
    if(WIN32)
        target_link_libraries(relational_desktop_benchmark PRIVATE psapi)
        target_link_libraries(relational_native_acceptance PRIVATE psapi)
    endif()
    add_executable(savefile_crash tests/savefile_crash.cpp)
    target_link_libraries(savefile_crash PRIVATE Qt6::Core)
    add_executable(export_failure_probe tests/export_failure_probe.cpp)
    target_include_directories(export_failure_probe PRIVATE desktop)
    target_link_libraries(export_failure_probe PRIVATE Qt6::Core)
    add_executable(chart_svg_probe tests/chart_svg_probe.cpp)
    target_link_libraries(chart_svg_probe PRIVATE Qt6::Core Qt6::Gui Qt6::Svg)
    add_test(NAME chart_svg_probe_smoke COMMAND chart_svg_probe --self-test)
    set_tests_properties(chart_svg_probe_smoke PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen" TIMEOUT 30)
    add_executable(desktop_tests tests/test_desktop.cpp)
    add_dependencies(desktop_tests savefile_crash)
    target_link_libraries(desktop_tests PRIVATE datahorizon_desktop Qt6::Test)
    target_compile_definitions(desktop_tests PRIVATE DATAHORIZON_FIXTURES="${CMAKE_CURRENT_SOURCE_DIR}/tests/fixtures")
    # Windows service startup and modal automation can exhaust a single
    # process timeout. Give each part its own view state and Qt text log.
    # An optional last argument splits the suite on the other platforms too.
    function(add_large_qt_suite suite log_name state_name timeout windows_parts)
        set(parts 1)
        if(WIN32)
            set(parts ${windows_parts})
        elseif(ARGC GREATER 5)
            set(parts ${ARGV5})
        endif()
        foreach(part RANGE 1 ${parts})
            if(parts GREATER 1)
                set(name "${suite}_${part}")
                set(state "${state_name}-${part}")
                add_test(NAME ${name} COMMAND "${CMAKE_COMMAND}"
                    "-DRUNNER=$<TARGET_FILE:${suite}_tests>" "-DLOG=${log_name}-${part}-tests.txt"
                    "-DPART=${part}" "-DPARTS=${parts}" -P "${CMAKE_CURRENT_SOURCE_DIR}/cmake/RunQtTestPart.cmake")
            else()
                set(name "${suite}")
                set(state "${state_name}")
                add_test(NAME ${name} COMMAND ${suite}_tests -o ${log_name}-tests.txt,txt)
            endif()
            set_tests_properties(${name} PROPERTIES TIMEOUT ${timeout}
                ENVIRONMENT "QT_QPA_PLATFORM=offscreen;DATAHORIZON_VIEW_STATE=${CMAKE_CURRENT_BINARY_DIR}/test-views-${state}.ini")
        endforeach()
    endfunction()
    # It took 1,172 of its 1,200 seconds on a hosted Mac.
    add_large_qt_suite(desktop desktop desktop 1200 6 3)
    add_executable(calculation_desktop_tests tests/test_calculation_desktop.cpp)
    target_link_libraries(calculation_desktop_tests PRIVATE datahorizon_desktop Qt6::Test)
    add_test(NAME calculation_desktop COMMAND calculation_desktop_tests -o calculation-desktop-tests.txt,txt)
    set_tests_properties(calculation_desktop PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;DATAHORIZON_VIEW_STATE=${CMAKE_CURRENT_BINARY_DIR}/test-views-calculation-desktop.ini" TIMEOUT 180)
    add_executable(python_workspace_tests tests/test_python_workspace.cpp)
    target_link_libraries(python_workspace_tests PRIVATE datahorizon_desktop Qt6::Test)
    target_compile_definitions(python_workspace_tests PRIVATE DATAHORIZON_FIXTURES="${CMAKE_CURRENT_SOURCE_DIR}/tests/fixtures")
    add_large_qt_suite(python_workspace python-workspace python 600 2)
    add_executable(chart_authoring_tests tests/test_chart_authoring.cpp)
    target_link_libraries(chart_authoring_tests PRIVATE datahorizon_desktop Qt6::Test)
    add_large_qt_suite(chart_authoring chart-authoring charts 600 3)
    add_executable(modern_ui_tests tests/test_modern_ui.cpp)
    target_link_libraries(modern_ui_tests PRIVATE datahorizon_desktop Qt6::Test)
    add_test(NAME modern_ui COMMAND modern_ui_tests -o modern-ui-tests.txt,txt)
    set_tests_properties(modern_ui PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;DATAHORIZON_VIEW_STATE=${CMAKE_CURRENT_BINARY_DIR}/test-views-modern-ui.ini" TIMEOUT 180)
    add_executable(function_helper_tests tests/test_function_helper.cpp)
    target_link_libraries(function_helper_tests PRIVATE datahorizon_desktop Qt6::Test)
    add_test(NAME function_helper COMMAND function_helper_tests -o function-helper-tests.txt,txt)
    set_tests_properties(function_helper PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;DATAHORIZON_VIEW_STATE=${CMAKE_CURRENT_BINARY_DIR}/test-views-function-helper.ini" TIMEOUT 180)
    add_executable(geometry_desktop_tests tests/test_geometry_desktop.cpp)
    target_link_libraries(geometry_desktop_tests PRIVATE datahorizon_desktop Qt6::Test)
    add_test(NAME geometry_desktop COMMAND geometry_desktop_tests -o geometry-desktop-tests.txt,txt)
    set_tests_properties(geometry_desktop PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;DATAHORIZON_VIEW_STATE=${CMAKE_CURRENT_BINARY_DIR}/test-views-geometry-desktop.ini" TIMEOUT 300)
    add_executable(styles_desktop_tests tests/test_styles_desktop.cpp)
    target_link_libraries(styles_desktop_tests PRIVATE datahorizon_desktop Qt6::Test)
    add_test(NAME styles_desktop COMMAND styles_desktop_tests -o styles-desktop-tests.txt,txt)
    set_tests_properties(styles_desktop PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;DATAHORIZON_VIEW_STATE=${CMAKE_CURRENT_BINARY_DIR}/test-views-styles-desktop.ini" TIMEOUT 300)
    add_executable(number_format_desktop_tests tests/test_number_format_desktop.cpp)
    target_link_libraries(number_format_desktop_tests PRIVATE datahorizon_desktop Qt6::Test)
    target_compile_definitions(number_format_desktop_tests PRIVATE DATAHORIZON_FIXTURES="${CMAKE_CURRENT_SOURCE_DIR}/tests/fixtures")
    add_test(NAME number_format_desktop COMMAND number_format_desktop_tests -o number-format-desktop-tests.txt,txt)
    set_tests_properties(number_format_desktop PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;DATAHORIZON_VIEW_STATE=${CMAKE_CURRENT_BINARY_DIR}/test-views-number-format-desktop.ini" TIMEOUT 300)
    add_executable(formula_reach_desktop_tests tests/test_formula_reach_desktop.cpp)
    target_link_libraries(formula_reach_desktop_tests PRIVATE datahorizon_desktop Qt6::Test)
    target_compile_definitions(formula_reach_desktop_tests PRIVATE DATAHORIZON_FIXTURES="${CMAKE_CURRENT_SOURCE_DIR}/tests/fixtures")
    add_test(NAME formula_reach_desktop COMMAND formula_reach_desktop_tests -o formula-reach-desktop-tests.txt,txt)
    set_tests_properties(formula_reach_desktop PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;DATAHORIZON_VIEW_STATE=${CMAKE_CURRENT_BINARY_DIR}/test-views-formula-reach-desktop.ini" TIMEOUT 300)
    add_executable(attachments_desktop_tests tests/test_attachments_desktop.cpp)
    target_link_libraries(attachments_desktop_tests PRIVATE datahorizon_desktop Qt6::Test)
    target_compile_definitions(attachments_desktop_tests PRIVATE DATAHORIZON_FIXTURES="${CMAKE_CURRENT_SOURCE_DIR}/tests/fixtures")
    add_test(NAME attachments_desktop COMMAND attachments_desktop_tests -o attachments-desktop-tests.txt,txt)
    set_tests_properties(attachments_desktop PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;DATAHORIZON_VIEW_STATE=${CMAKE_CURRENT_BINARY_DIR}/test-views-attachments-desktop.ini" TIMEOUT 300)
    add_executable(conditional_formats_desktop_tests tests/test_conditional_formats_desktop.cpp)
    target_link_libraries(conditional_formats_desktop_tests PRIVATE datahorizon_desktop Qt6::Test)
    add_test(NAME conditional_formats_desktop COMMAND conditional_formats_desktop_tests -o conditional-formats-desktop-tests.txt,txt)
    set_tests_properties(conditional_formats_desktop PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;DATAHORIZON_VIEW_STATE=${CMAKE_CURRENT_BINARY_DIR}/test-views-conditional.ini" TIMEOUT 300)
    add_executable(validations_desktop_tests tests/test_validations_desktop.cpp)
    target_link_libraries(validations_desktop_tests PRIVATE datahorizon_desktop Qt6::Test)
    target_compile_definitions(validations_desktop_tests PRIVATE DATAHORIZON_FIXTURES="${CMAKE_CURRENT_SOURCE_DIR}/tests/fixtures")
    add_test(NAME validations_desktop COMMAND validations_desktop_tests -o validations-desktop-tests.txt,txt)
    set_tests_properties(validations_desktop PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;DATAHORIZON_VIEW_STATE=${CMAKE_CURRENT_BINARY_DIR}/test-views-validations-desktop.ini" TIMEOUT 300)
    add_executable(managed_sql_desktop_tests tests/test_managed_sql_desktop.cpp)
    target_link_libraries(managed_sql_desktop_tests PRIVATE datahorizon_desktop Qt6::Test)
    add_test(NAME managed_sql_desktop COMMAND managed_sql_desktop_tests -o managed-sql-desktop-tests.txt,txt)
    set_tests_properties(managed_sql_desktop PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;DATAHORIZON_VIEW_STATE=${CMAKE_CURRENT_BINARY_DIR}/test-views-managed-sql-desktop.ini" TIMEOUT 120)
    add_executable(views_desktop_tests tests/test_views_desktop.cpp)
    target_link_libraries(views_desktop_tests PRIVATE datahorizon_desktop Qt6::Test)
    target_compile_definitions(views_desktop_tests PRIVATE
        DATAHORIZON_SERVICE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/service"
        DATAHORIZON_PYTHON="${DATAHORIZON_PYTHON_EXECUTABLE}")
    add_large_qt_suite(views_desktop views-desktop views-desktop 900 3)
    add_executable(view_wizard_tests tests/test_view_wizard.cpp)
    target_link_libraries(view_wizard_tests PRIVATE datahorizon_desktop Qt6::Test)
    target_compile_definitions(view_wizard_tests PRIVATE
        DATAHORIZON_SERVICE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/service"
        DATAHORIZON_PYTHON="${DATAHORIZON_PYTHON_EXECUTABLE}")
    add_large_qt_suite(view_wizard view-wizard view-wizard 600 3)
    foreach(suite excel_shortcuts recent_workbooks)
        string(REPLACE "_" "-" suite_name ${suite})
        add_executable(${suite}_tests tests/test_${suite}.cpp)
        target_link_libraries(${suite}_tests PRIVATE datahorizon_desktop Qt6::Test)
        target_compile_definitions(${suite}_tests PRIVATE
            DATAHORIZON_SERVICE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/service"
            DATAHORIZON_PYTHON="${DATAHORIZON_PYTHON_EXECUTABLE}")
        add_large_qt_suite(${suite} ${suite_name} ${suite_name} 600 2)
    endforeach()
    if(WIN32)
        # Qt's offscreen plugin has no Windows font database. Without a
        # font directory it measures labels using the placeholder glyphs.
        # Tests resolve Python as the application does, so no override is set.
        file(TO_CMAKE_PATH "$ENV{SystemRoot}/Fonts" windows_fonts)
        get_property(native_tests DIRECTORY PROPERTY TESTS)
        set_property(TEST ${native_tests} APPEND PROPERTY ENVIRONMENT "QT_QPA_FONTDIR=${windows_fonts}")
    endif()
    if(WIN32)
        # Starting processes is slow on Windows, and much of this suite does.
        foreach(part RANGE 1 4)
            add_test(NAME service_${part} COMMAND "${Python3_EXECUTABLE}" tests/run_service_part.py ${part} 4)
            set_tests_properties(service_${part} PROPERTIES WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
                ENVIRONMENT "PYTHONPATH=${CMAKE_CURRENT_SOURCE_DIR}/service" TIMEOUT 3600)
        endforeach()
    else()
        add_test(NAME service COMMAND "${Python3_EXECUTABLE}" -m unittest discover -s tests -v)
        # Allow the same 40 minutes as the minimum Python job on hosted macOS.
        set_tests_properties(service PROPERTIES WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
            ENVIRONMENT "PYTHONPATH=${CMAKE_CURRENT_SOURCE_DIR}/service" TIMEOUT 2400)
    endif()
endif()

install(TARGETS DataHorizon BUNDLE DESTINATION . RUNTIME DESTINATION bin)
if(APPLE)
    install(DIRECTORY service/datahorizon DESTINATION DataHorizon.app/Contents/Resources/service
        PATTERN __pycache__ EXCLUDE)
    install(FILES "${CMAKE_CURRENT_BINARY_DIR}/source.json" DESTINATION DataHorizon.app/Contents/Resources)
    install(FILES COPYING LICENSES.md DESTINATION DataHorizon.app/Contents/Resources/licenses)
    install(DIRECTORY packaging/python/ DESTINATION DataHorizon.app/Contents/Resources/licenses/python)
    if(Qt6_VERSION VERSION_EQUAL "6.12.0")
        install(DIRECTORY packaging/qt/6.12.0/ DESTINATION DataHorizon.app/Contents/Resources/licenses/qt-6.12.0)
    elseif(DATAHORIZON_RUNTIME_ROOT)
        message(FATAL_ERROR "This distribution tier requires Qt 6.12.0 and its matching dependency materials")
    endif()
    if(DATAHORIZON_RUNTIME_ROOT)
        install(DIRECTORY "${DATAHORIZON_RUNTIME_ROOT}/" DESTINATION DataHorizon.app/Contents/Resources/runtime USE_SOURCE_PERMISSIONS
            PATTERN __pycache__ EXCLUDE)
    endif()
else()
    install(DIRECTORY service/datahorizon DESTINATION share/datahorizon/service
        PATTERN __pycache__ EXCLUDE)
    install(FILES COPYING LICENSES.md DESTINATION share/datahorizon/licenses)
endif()
if(WIN32 AND DATAHORIZON_RUNTIME_ROOT)
    install(DIRECTORY "${DATAHORIZON_RUNTIME_ROOT}/" DESTINATION share/datahorizon/runtime PATTERN __pycache__ EXCLUDE)
    # The license texts are those of the macOS runtime. The records of the build and its sources are not.
    install(DIRECTORY packaging/python/licenses packaging/python-windows-x64/ DESTINATION share/datahorizon/licenses/python)
    add_executable(datahorizon_cli_launcher desktop/cli_main_windows.cpp)
    set_target_properties(datahorizon_cli_launcher PROPERTIES OUTPUT_NAME datahorizon-cli)
    install(TARGETS datahorizon_cli_launcher RUNTIME DESTINATION bin)
endif()
if(UNIX AND NOT APPLE)
    install(FILES desktop/datahorizon.desktop DESTINATION share/applications)
    foreach(icon_size 16 24 32 48 64 128 256 512)
        install(FILES desktop/icons/png/datahorizon-${icon_size}.png
            DESTINATION share/icons/hicolor/${icon_size}x${icon_size}/apps
            RENAME datahorizon.png)
    endforeach()
    install(FILES desktop/icons/datahorizon.png
        DESTINATION share/icons/hicolor/1024x1024/apps)
endif()
qt_generate_deploy_app_script(TARGET DataHorizon OUTPUT_SCRIPT deploy_script
    NO_UNSUPPORTED_PLATFORM_ERROR)
install(SCRIPT "${deploy_script}")
if(APPLE AND DATAHORIZON_RUNTIME_ROOT)
    # Use a distinct name on case-insensitive filesystems. A native launcher's
    # embedded signature survives filesystem copies unlike script xattrs.
    add_executable(datahorizon_cli_launcher desktop/cli_main.cpp)
    set_target_properties(datahorizon_cli_launcher PROPERTIES OUTPUT_NAME datahorizon-cli)
    install(TARGETS datahorizon_cli_launcher RUNTIME DESTINATION DataHorizon.app/Contents/MacOS)
    install(CODE "execute_process(COMMAND \"${CMAKE_COMMAND}\" \"-DAPP_BUNDLE=\${CMAKE_INSTALL_PREFIX}/DataHorizon.app\" -P \"${CMAKE_CURRENT_SOURCE_DIR}/cmake/SignDevelopmentBundle.cmake\" COMMAND_ERROR_IS_FATAL ANY)")
endif()

find_package(Doxygen QUIET OPTIONAL_COMPONENTS dot)
if(Doxygen_FOUND)
    if(TARGET Doxygen::dot)
        set(DATAHORIZON_HAVE_DOT YES)
        get_filename_component(DATAHORIZON_DOT_PATH "${DOXYGEN_DOT_EXECUTABLE}" DIRECTORY)
    else()
        set(DATAHORIZON_HAVE_DOT NO)
        set(DATAHORIZON_DOT_PATH "")
    endif()
    configure_file(docs/dev/Doxyfile.in "${CMAKE_CURRENT_BINARY_DIR}/Doxyfile" @ONLY)
    add_custom_target(dev-docs
        COMMAND Doxygen::doxygen "${CMAKE_CURRENT_BINARY_DIR}/Doxyfile"
        WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
        COMMENT "Generating developer API documentation with Doxygen"
        VERBATIM)
endif()

# Report findings without failing the build. See docs/dev/static-analysis.md.
set(static_analysis_command "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tools/static_analysis.py"
    --build "${CMAKE_CURRENT_BINARY_DIR}")
add_custom_target(clang-tidy COMMAND ${static_analysis_command} --tool clang-tidy USES_TERMINAL VERBATIM)
add_custom_target(cppcheck COMMAND ${static_analysis_command} --tool cppcheck USES_TERMINAL VERBATIM)
add_custom_target(static-analysis COMMAND ${static_analysis_command} USES_TERMINAL VERBATIM)
add_dependencies(clang-tidy autogen)
add_dependencies(static-analysis autogen)
