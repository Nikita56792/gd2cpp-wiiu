#include "content/mesh_loader.h"
#include <cassert>
#include <chrono>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <vector>
#include <cstring>

int main(int argc,char** argv) {
    assert(argc==2);
    unsigned count=0;
    const auto start=std::chrono::steady_clock::now();
    for (const auto& entry:std::filesystem::directory_iterator(argv[1])) {
        if (entry.path().extension()!=".mesh") continue;
        std::unique_ptr<Mesh> mesh; std::string error;
        if (!content::loadMeshFromFile(entry.path().string(),mesh,error)) {
            fprintf(stderr,"%s: %s\n",entry.path().c_str(),error.c_str());return 1;
        }
        std::ifstream file(entry.path(),std::ios::binary);
        std::vector<unsigned char> bytes((std::istreambuf_iterator<char>(file)),{});
        auto be=[](const unsigned char* p){return (uint32_t(p[0])<<24)|(uint32_t(p[1])<<16)|(uint32_t(p[2])<<8)|p[3];};
        assert(mesh->vertices.size()==be(bytes.data()));
        assert(mesh->indices.size()==be(bytes.data()+4));
        for (size_t i=0;i<mesh->vertices.size();++i) {
            const auto* source=bytes.data()+32+i*36;
            const auto* actual=reinterpret_cast<const unsigned char*>(&mesh->vertices[i]);
            for (int field=0;field<8;++field) {
                uint32_t bits;std::memcpy(&bits,actual+field*4,4);
                assert(bits==be(source+field*4));
            }
            assert(!std::memcmp(actual+32,source+32,4));
        }
        ++count;
    }
    const auto tmp=std::filesystem::temp_directory_path()/"openbr-mesh-validation.tmp";
    auto rejected=[&](const std::vector<char>& bytes){
        {std::ofstream f(tmp,std::ios::binary);f.write(bytes.data(),bytes.size());}
        std::unique_ptr<Mesh> mesh;std::string error;
        assert(!content::loadMeshFromFile(tmp.string(),mesh,error));assert(!error.empty());
    };
    rejected(std::vector<char>(5));
    std::vector<char> bytes(75);bytes[3]=1;bytes[7]=3;
    bytes[69]=1;rejected(bytes); // index1 references vertex1; only vertex0 exists
    bytes[69]=0;bytes[0]=char(0xff);rejected(bytes); // count overflow
    std::filesystem::remove(tmp);
    printf("PASS %u complete mesh payloads, endian conversion and malformed GPU-index rejection (%.1f ms)\n",count,
        std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count());
}
