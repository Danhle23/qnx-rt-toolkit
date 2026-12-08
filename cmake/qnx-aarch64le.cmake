set(CMAKE_SYSTEM_NAME QNX)
set(CMAKE_SYSTEM_PROCESSOR aarch64le)

if(NOT DEFINED ENV{QNX_HOST} OR NOT DEFINED ENV{QNX_TARGET})
    message(
        FATAL_ERROR
        "QNX_HOST and QNX_TARGET environment variables must be set. "
        "Source qnxsdp-env.sh from your QNX 8.0 SDP installation first."
    )
endif()

set(QNX_HOST_DIR "$ENV{QNX_HOST}")
set(QNX_TARGET_DIR "$ENV{QNX_TARGET}")

if(EXISTS "${QNX_HOST_DIR}/usr/bin/qcc")
    set(CMAKE_C_COMPILER "${QNX_HOST_DIR}/usr/bin/qcc")
    set(CMAKE_C_COMPILER_TARGET gcc_ntoaarch64le)
endif()

if(EXISTS "${QNX_HOST_DIR}/usr/bin/Q++")
    set(CMAKE_CXX_COMPILER "${QNX_HOST_DIR}/usr/bin/Q++")
    set(CMAKE_CXX_COMPILER_TARGET gcc_ntoaarch64le)
elseif(EXISTS "${QNX_HOST_DIR}/usr/bin/q++")
    set(CMAKE_CXX_COMPILER "${QNX_HOST_DIR}/usr/bin/q++")
    set(CMAKE_CXX_COMPILER_TARGET gcc_ntoaarch64le)
elseif(EXISTS "${QNX_HOST_DIR}/usr/bin/qcc")
    set(CMAKE_CXX_COMPILER "${QNX_HOST_DIR}/usr/bin/qcc")
    set(CMAKE_CXX_COMPILER_TARGET gcc_ntoaarch64le_cxx)
endif()

set(CMAKE_AR "${QNX_HOST_DIR}/usr/bin/aarch64-unknown-nto-qnx8.0.0-ar" CACHE FILEPATH "QNX archiver")
set(CMAKE_RANLIB "${QNX_HOST_DIR}/usr/bin/aarch64-unknown-nto-qnx8.0.0-ranlib" CACHE FILEPATH "QNX ranlib")

set(CMAKE_SYSROOT "${QNX_TARGET_DIR}")
set(CMAKE_FIND_ROOT_PATH "${QNX_TARGET_DIR}/aarch64le")
set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)
