#define OPENBR_DEFERRED_FILE_MANUAL 1
#include "core/godot_file_access.h"
#include <cassert>
#include <filesystem>
#include <iostream>
Vec3 gd_camera_ray_origin(const Vec2&) {return {};}
Vec3 gd_camera_project_position(const Vec2&,float) {return {};}
int main(int argc,char** argv) {
    assert(argc==2);godot_files::userRoot=argv[1];
    const std::string name="user://test.shell",path=godot_files::path(name);
    auto write=[&](int value) {auto f=FileAccess::open(name,FileAccess::WRITE);assert(f);assert(f->store_var(value));f->close();};
    write(1);write(2);write(3);
    assert(deferred_files::state().order.size()==1);
    assert(!std::filesystem::exists(path));
    assert(FileAccess::file_exists(name));
    auto directory=DirAccess::open("user://");assert(directory);
    auto files=directory->get_files();assert(std::find(files.begin(),files.end(),"test.shell")!=files.end());
    auto reader=FileAccess::open(name,FileAccess::READ);assert(reader && reader->get_var().asInt()==3);
    // A reader owns an immutable snapshot even when the same file is replaced.
    write(4);reader->seek(0);assert(reader->get_var().asInt()==3);reader->close();
    assert(deferred_files::flush() && std::filesystem::exists(path));
    assert(DirAccess::remove_absolute(name)==0 && !FileAccess::file_exists(name));
    assert(!FileAccess::open(name,FileAccess::READ));
    write(5);assert(deferred_files::state().order.size()==1);
    assert(deferred_files::flush());
    auto newest=FileAccess::open(name,FileAccess::READ);assert(newest && newest->get_var().asInt()==5);newest->close();
    assert(DirAccess::remove_absolute(name)==0);assert(deferred_files::shutdown());assert(!std::filesystem::exists(path));
    auto empty=FileAccess::open("user://empty",FileAccess::WRITE);assert(empty);empty->close();
    empty=FileAccess::open("user://empty",FileAccess::READ);assert(empty && empty->get_length()==0);empty->close();
    auto mixed=FileAccess::open("user://mixed",FileAccess::WRITE_READ);
    assert(mixed && mixed->store_string("text\r\n") && mixed->get_as_text(true)=="text\n");
    mixed->seek(1);assert(mixed->store_string("A") && mixed->get_as_text()=="tAxt\r\n");
    mixed->seek(0);assert(mixed->get_line()=="tAxt");mixed->close();
    mixed=FileAccess::open("user://mixed",FileAccess::READ_WRITE);assert(mixed);
    mixed->seek(10);assert(mixed->store_8(42) && mixed->get_length()==11);
    mixed->seek(9);assert(mixed->get_8()==0 && mixed->get_8()==42);mixed->close();
    assert(deferred_files::flush());
    // Recover from an unavailable parent without losing the latest snapshot.
    const std::string blocked=path+".blocked";
    {auto* f=std::fopen(blocked.c_str(),"wb");assert(f);std::fclose(f);}
    deferred_files::write(blocked+"/retry", "ok",2);assert(!deferred_files::flush());
    std::remove(blocked.c_str());assert(deferred_files::flush());assert(std::filesystem::exists(blocked+"/retry"));
    std::cout<<"PASS: queued/coalesced saves, immutable readers, remove/recreate, empty file and durable drain\n";
}
