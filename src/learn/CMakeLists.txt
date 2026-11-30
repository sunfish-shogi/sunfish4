cmake_minimum_required(VERSION 3.10)

project(sunfish_ln CXX)

set(CMAKE_VERBOSE_MAKEFILE ON)

option(SUNFISH_USE_NNUE "Build with the NNUE positional evaluator" OFF)
if(SUNFISH_USE_NNUE)
    message(FATAL_ERROR "The legacy learning tool requires -DSUNFISH_USE_NNUE=OFF")
endif()

include(../Common.cmake)

include_directories("..")

add_subdirectory(../search "${CMAKE_CURRENT_BINARY_DIR}/search")
add_subdirectory(../core "${CMAKE_CURRENT_BINARY_DIR}/core")
add_subdirectory(../common "${CMAKE_CURRENT_BINARY_DIR}/common")
add_subdirectory(../logger "${CMAKE_CURRENT_BINARY_DIR}/logger")

add_executable(sunfish_ln
    batch/BatchLearning.cpp
    batch/BatchLearning.hpp
    gradient/Gradient.cpp
    gradient/Gradient.hpp
    online/OnlineLearning.cpp
    online/OnlineLearning.hpp
    training_data/MoveLearning.cpp
    training_data/MoveLearning.hpp
    training_data/TrainingData.cpp
    training_data/TrainingData.hpp
    util/LearningUtil.cpp
    util/LearningUtil.hpp
    Main.cpp
)

target_link_libraries(sunfish_ln search)
target_link_libraries(sunfish_ln core)
target_link_libraries(sunfish_ln common)
target_link_libraries(sunfish_ln logger)
