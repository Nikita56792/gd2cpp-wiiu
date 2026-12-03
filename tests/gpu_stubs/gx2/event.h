#pragma once
#include <cstdint>
using OSTime=std::uint64_t;
using BOOL=int;
BOOL GX2DrawDone();
OSTime GX2GetLastSubmittedTimeStamp();
OSTime GX2GetRetiredTimeStamp();
