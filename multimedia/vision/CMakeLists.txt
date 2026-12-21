cmake_minimum_required(VERSION 3.20)
project(nexora_vision LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_library(nexora_vision_contract INTERFACE)
target_include_directories(nexora_vision_contract INTERFACE include)

add_library(nexora_vision_stub STATIC src/vision_stub.cpp)
target_link_libraries(nexora_vision_stub PUBLIC nexora_vision_contract)
