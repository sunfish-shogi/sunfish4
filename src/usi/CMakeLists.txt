cmake_minimum_required(VERSION 3.10)

project(sunfish_usi CXX)

set(CMAKE_VERBOSE_MAKEFILE ON)

include(../Common.cmake)

include_directories("..")

add_subdirectory(../search "${CMAKE_CURRENT_BINARY_DIR}/search")
add_subdirectory(../book "${CMAKE_CURRENT_BINARY_DIR}/book")
add_subdirectory(../core "${CMAKE_CURRENT_BINARY_DIR}/core")
add_subdirectory(../common "${CMAKE_CURRENT_BINARY_DIR}/common")
add_subdirectory(../logger "${CMAKE_CURRENT_BINARY_DIR}/logger")

add_executable(sunfish_usi
    client/UsiClient.cpp
    client/UsiClient.hpp
    Main.cpp
)

target_link_libraries(sunfish_usi search)
target_link_libraries(sunfish_usi book)
target_link_libraries(sunfish_usi core)
target_link_libraries(sunfish_usi common)
target_link_libraries(sunfish_usi logger)

set(NNUE_RECORD_SOURCES
    ../../tools/nnue/records.cpp
    ../learn/training_data/TrainingData.cpp
)

if(SUNFISH_USE_NNUE)
    add_executable(sunfish_nnue_bonanza_data EXCLUDE_FROM_ALL
        ../../tools/nnue/bonanza_data.cpp
        ../learn/training_data/Bonanza.cpp
        ${NNUE_RECORD_SOURCES}
    )
    target_link_libraries(sunfish_nnue_bonanza_data search core common logger)
elseif(NOT MATERIAL_LEARNING_ONLY)
    add_executable(sunfish_nnue_data EXCLUDE_FROM_ALL
        ../../tools/nnue/distill.cpp
        ${NNUE_RECORD_SOURCES}
    )
    target_link_libraries(sunfish_nnue_data search core common logger)
endif()
