cmake_minimum_required(VERSION 3.16)
project(nexora_vision LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

find_package(X11 REQUIRED)
find_package(PNG REQUIRED)

add_executable(nexora-vision
  src/main.cpp
  src/server.cpp
  src/service.cpp
  src/x11_capture.cpp
  src/png_writer.cpp)

target_link_libraries(nexora-vision PRIVATE X11::X11 PNG::PNG)
target_compile_options(nexora-vision PRIVATE -Wall -Wextra -fstack-protector-strong)
target_compile_definitions(nexora-vision PRIVATE _FORTIFY_SOURCE=2)

install(TARGETS nexora-vision RUNTIME DESTINATION bin)
