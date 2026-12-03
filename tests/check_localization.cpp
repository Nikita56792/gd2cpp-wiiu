#include "core/localization.h"
#include <cassert>
#include <iostream>
int main() {
 for(const char* language : {"BR","DE","EE","EN","ES LATAM","ES","FR","IT","JA","KO","PL","PT","RU","TR","UA","ZHS","ZHT"}) {
  assert(localization::select(language));
  assert(localization::messages.size()>=153);
  assert(localization::translate("MP_UI MULTIPLAYER")!="MP_UI MULTIPLAYER");
  assert(!localization::translate("DRILL").empty());
  for (int i = 0; i < 9; ++i) {
   const std::string k = "INTRO_RULES_" + std::to_string(i);
   assert(localization::translate(k) != k && !localization::translate(k).empty());
  }
 }
 for(const auto& pair : {std::pair{"ET","EE"}, {"ES_419","ES LATAM"}, {"PT_BR","BR"}, {"PT_PT","PT"}, {"UK","UA"}, {"ru","RU"}}) {
  assert(localization::select(pair.first)); assert(localization::locale==pair.second);
 }
 assert(localization::select("EN"));
 assert(localization::translate("START") == "START");
 assert(localization::translate("DRILL") == "YOU KNOW THE DRILL.");
 assert(localization::translate("INTRO_RULES_0") == "THE RULES ARE SIMPLE:");
 assert(localization::translate("INTRO_RULES_8") == "SHALL WE BEGIN?");
 assert(localization::translate("PHONE DESC").find('\n') != std::string::npos);
 assert(localization::select("RU"));
 assert(localization::translate("START") == "НАЧАТЬ");
 assert(localization::translate("INTRO_RULES_0") == "ПРАВИЛА ПРОСТЫ:");
 assert(localization::translate("INTRO_RULES_8") == "НАЧНЁМ?");
 assert(localization::translate("UNKNOWN_TEST_KEY") == "UNKNOWN_TEST_KEY");
 assert(!localization::select("../EN"));
 assert(!localization::load("/dev/null", "EN"));
 assert(localization::translate("START") == "НАЧАТЬ");
 std::cout << "PASS: all 17 source catalogs, saved locale aliases, EN/RU, multiline UTF-8, missing key and invalid catalog\n";
}
