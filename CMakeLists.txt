cmake_minimum_required(VERSION 3.16)
project(qnx_rt_toolkit VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_library(qnx_rt_headers INTERFACE)
target_include_directories(
    qnx_rt_headers
    INTERFACE
        $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/cpp/include>
        $<INSTALL_INTERFACE:include>
)

add_executable(qnx_rt_jitter cpp/src/jitter_analyzer.cpp)
target_link_libraries(qnx_rt_jitter PRIVATE qnx_rt_headers)
target_compile_options(
    qnx_rt_jitter
    PRIVATE
        -Wall
        -Wextra
        -Wconversion
        -Wshadow
        -Werror
)

include(CTest)
if(BUILD_TESTING)
    add_executable(qnx_rt_jitter_tests cpp/tests/test_jitter_analyzer.cpp)
    target_link_libraries(qnx_rt_jitter_tests PRIVATE qnx_rt_headers)
    target_compile_options(
        qnx_rt_jitter_tests
        PRIVATE
            -Wall
            -Wextra
            -Wconversion
            -Wshadow
            -Werror
    )
    add_test(NAME qnx_rt_jitter_tests COMMAND qnx_rt_jitter_tests)
endif()
