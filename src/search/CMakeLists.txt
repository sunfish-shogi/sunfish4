cmake_minimum_required(VERSION 3.10)

add_library(search STATIC
    eval/EvalCache.hpp
    eval/Evaluator.cpp
    eval/Evaluator.hpp
    eval/Material.cpp
    eval/Material.hpp
    eval/Score.hpp
    history/History.hpp
    mate/Mate.cpp
    mate/Mate.hpp
	Param.hpp
    RandomSearcher.cpp
    RandomSearcher.hpp
    SearchConfig.hpp
    Searcher.cpp
    Searcher.hpp
    SearchHandler.cpp
    SearchHandler.hpp
    SearchInfo.hpp
    SearchResult.hpp
    see/SEE.cpp
    see/SEE.hpp
    shek/HandSet.hpp
    shek/SCRDetector.cpp
    shek/SCRDetector.hpp
    shek/ShekElement.hpp
    shek/ShekSlots.hpp
    shek/ShekState.hpp
    shek/ShekTable.hpp
    table/HashTable.hpp
    time/TimeManager.cpp
    time/TimeManager.hpp
    tree/NodeStat.hpp
    tree/PV.hpp
    tree/Tree.cpp
    tree/Tree.hpp
    tt/TT.hpp
    tt/TTElement.cpp
    tt/TTElement.hpp
    tt/TTSlots.cpp
    tt/TTSlots.hpp
    util/SearchUtil.hpp
)

target_compile_definitions(search PUBLIC SUNFISH_USE_NNUE=$<BOOL:${SUNFISH_USE_NNUE}>)

if(SUNFISH_USE_NNUE)
    target_compile_definitions(search PUBLIC
        SUNFISH_NNUE_KING_RELATIVE=${SUNFISH_NNUE_KING_RELATIVE}
        SUNFISH_NNUE_MIRRORED_HALF_KP=${SUNFISH_NNUE_MIRRORED_HALF_KP}
        SUNFISH_NNUE_HIDDEN_SIZE=${SUNFISH_NNUE_HIDDEN_SIZE}
    )
    target_compile_definitions(search PRIVATE SUNFISH_NNUE_WEIGHTS_FILE="${EVAL_WEIGHTS}")
    set(SUNFISH_NNUE_POSITION_PERCENT "100" CACHE STRING "Experimental NNUE positional score percentage")
    if(NOT "${SUNFISH_NNUE_POSITION_PERCENT}" MATCHES "^([1-9][0-9]?|1[0-9][0-9]|200)$")
        message(FATAL_ERROR "SUNFISH_NNUE_POSITION_PERCENT must be an integer from 1 to 200")
    endif()
    set_property(SOURCE eval/Evaluator.cpp APPEND PROPERTY COMPILE_DEFINITIONS
        SUNFISH_NNUE_POSITION_PERCENT=${SUNFISH_NNUE_POSITION_PERCENT})
    target_sources(search PRIVATE eval/Nnue.cpp eval/Nnue.hpp)
else()
    target_sources(search PRIVATE eval/FeatureTemplates.hpp eval/FeatureVector.cpp eval/FeatureVector.hpp)
endif()
