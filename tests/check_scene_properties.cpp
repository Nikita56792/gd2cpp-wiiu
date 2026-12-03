#include "scene/script_node_bridge.h"
#include "ui/ui_layout.h"
#include "core/localization.h"
#include "scene/script_type.h"
#include "content/scene_paths.h"
struct FixturePickup : Node {};
struct FixtureInteraction : Node {
    std::string interactionAlias="text dealer";
    bool& interactionAllowed=(Node::interactionAllowed=true,Node::interactionAllowed);
};
#include <cassert>
#include <cmath>
#include <iostream>
Vec3 gd_camera_ray_origin(const Vec2&) { return {}; }
Vec3 gd_camera_project_position(const Vec2&,float) { return {}; }
int main() {
    Node skeleton;
    auto bone=std::make_unique<Node>(); Node* boneRef=bone.get(); skeleton.addChild(std::move(bone));
    const auto poseVersion=boneRef->getTransformVersion();
    skeleton.setVisible(false); skeleton.setModulateColor({.3f,.5f,.7f,1});
    assert(boneRef->getTransformVersion()==poseVersion);
    skeleton.setLocalPosition({1,2,3});
    assert(boneRef->getTransformVersion()!=poseVersion);

    FixturePickup pickup; pickup.scriptClass="FixturePickup";
    FixtureInteraction interaction; interaction.scriptClass="FixtureInteraction";
    Node plain;
    assert(gd_script_cast<FixturePickup>(&pickup)==&pickup);
    assert(!gd_script_cast<FixturePickup>(&interaction));
    assert(godot_is_type<FixturePickup>(static_cast<Node*>(&pickup)));
    assert(!godot_is_type<FixturePickup>(static_cast<Node*>(&interaction)));
    assert(!godot_is_type<FixturePickup>(&plain));
    assert(godot_is_type<Node>(&plain));
    assert(!gd_engine_is_type(&plain,"StaticBody3D"));
    plain.ui.typeName="StaticBody3D";
    assert(gd_engine_is_type(&plain,"StaticBody3D"));
    Node host; host.scriptInstance=&pickup;
    assert(gd_script_cast<FixturePickup>(&host)==&pickup);
    assert(godot_is_type<FixturePickup>(&host));
    // The dealer target's script is attached to a specialized physics host.
    // Selecting it via a child list must preserve script fields and reference
    // members, rather than interpreting host storage as the derived object.
    Node targets;
    auto collider=std::make_unique<Node>(); collider->name="StaticBody3D";
    collider->ui.typeName="StaticBody3D"; collider->scriptInstance=&interaction;
    Node* colliderHost=collider.get(); targets.addChild(std::move(collider));
    Node* found=nullptr;
    for(Node* child:targets.getChildrenArray())
        if(godot_is_type<FixtureInteraction>(child)) { found=child; break; }
    assert(found==colliderHost);
    auto* selected=gd_script_cast<FixtureInteraction>(found);
    assert(selected==&interaction && selected->interactionAllowed);
    assert(selected->interactionAlias=="text dealer");
    selected->interactionAllowed=false;
    assert(!interaction.Node::interactionAllowed);

    assert(content::resolveRelativeScenePath("__prefab/shell branch","..") == "__prefab");
    assert(content::resolveRelativeScenePath("__prefab/pickup",".") == "__prefab/pickup");
    assert(content::resolveRelativeScenePath("__prefab/pickup","../StaticBody3D") == "__prefab/StaticBody3D");
    assert(content::resolveRelativeScenePath("a/b","Camera") == "Camera");
    assert(content::resolveRelativeScenePath("a/b","").empty());
    // Mutating UI/bones that were never batched must not rebuild the world.
    Node unbatched; unbatched.captureStaticBaseline();
    auto batchGeneration=Node::getStaticBatchMutationGeneration();
    unbatched.setLocalPosition({1,0,0});
    assert(Node::getStaticBatchMutationGeneration()==batchGeneration);
    Node batchParent;
    auto batched=std::make_unique<Node>(); Node* batchChild=batched.get();
    batchParent.addChild(std::move(batched)); batchParent.captureStaticBaseline();
    batchChild->inStaticRenderBatch=true;
    batchParent.setLocalPosition({1,0,0});
    assert(Node::getStaticBatchMutationGeneration()!=batchGeneration);
    assert(!batchChild->isRuntimeStatic());
    batchGeneration=Node::getStaticBatchMutationGeneration();
    batchParent.setLocalPosition({2,0,0});
    assert(Node::getStaticBatchMutationGeneration()==batchGeneration);
    // Actual reflected keyboard-key basis: translating it may never turn the
    // hidden support upside down or move its visible child above the machine.
    Node key;
    Mat4 reflected=Mat4::identity();
    reflected.m[0]=.721775f; reflected.m[5]=-.0769065f; reflected.m[10]=.721775f;
    reflected.m[4]=.000003f; // also retain authored shear exactly
    reflected.m[12]=-6.76814f; reflected.m[13]=-1.22769f; reflected.m[14]=2.37972f;
    key.setLocalTransformMatrix(reflected);
    auto cap=std::make_unique<Node>(); Node* capRaw=cap.get();
    cap->position={0,11.5946f,0}; key.addChild(std::move(cap));
    const Mat4 originalCap=capRaw->getGlobalTransform();
    for (int press=0;press<10;++press) {
        key.setLocalPosition({reflected.m[12],-1.958f,reflected.m[14]});
        Mat4 down=key.getLocalTransform();
        for (int n=0;n<12;++n) assert(down.m[n]==reflected.m[n]);
        key.position.y=reflected.m[13]; // direct script-field writes follow the same rule
        Mat4 up=key.getLocalTransform(),capWorld=capRaw->getGlobalTransform();
        for (int n=0;n<12;++n) assert(up.m[n]==reflected.m[n]);
        for (int n=0;n<16;++n) assert(capWorld.m[n]==originalCap.m[n]);
    }
    // Authored TextShaker moves the dialogue Control by subpixel amounts.
    // Its descendant labels and backdrop must share that movement without
    // replacing any simultaneous AnimationPlayer offset.
    Node dialogue; dialogue.ui.enabled=true;
    auto jitterLabel=std::make_unique<Node>(); jitterLabel->ui.enabled=true;
    jitterLabel->ui.left=160; jitterLabel->ui.right=1120; jitterLabel->ui.top=577.34f; jitterLabel->ui.bottom=670.34f;
    Node* dialogueLabel=jitterLabel.get(); dialogue.addChild(std::move(jitterLabel));
    auto before=uiWorldRect(dialogueLabel);
    dialogue.position={.375f,.75f,0}; dialogue.ui.animOffset2D={2,3};
    auto shaking=uiWorldRect(dialogueLabel);
    assert(std::abs(shaking.left-before.left-2.375f)<.0001f);
    assert(std::abs(shaking.top-before.top-3.75f)<.0001f);
    dialogue.position={}; dialogue.ui.animOffset2D={};
    assert(uiWorldRect(dialogueLabel).top==before.top);
    Node root;
    auto parent=std::make_unique<Node>(); parent->name="parent";
    Node* p=parent.get(); root.addChild(std::move(parent));
    auto child=std::make_unique<Node>(); child->name="child";
    Node* c=child.get(); p->addChild(std::move(child));
    Mat4 matrix=Mat4::identity(); matrix.m[12]=10;
    p->setLocalTransformMatrix(matrix);
    c->setLocalPosition({2,0,0});
    assert(c->getGlobalTransform().m[12]==12);
    p->position.x=20;
    assert(c->getGlobalTransform().m[12]==22);
    p->rotation_degrees.y=90;
    assert(std::abs(c->getGlobalTransform().m[14]+2)<.00001f);
    assert(std::abs(p->position.x-20)<.00001f);
    Node script;
    script.scriptHost=p; script.parent=p->parent;
    ScriptNodeBridge bridge(&script,p);
    assert(script.getNode("child")==c && script.get_child(0)==c);
    script.visible=false; script.text="source";
    bridge.synchronize();
    assert(!p->visible && p->text=="source");
    p->setLocalPosition({30,0,0}); p->text="animation";
    bridge.synchronize();
    assert(script.position.x==30 && script.text=="animation");
    Node particle;
    int restarts=0;
    particle.signal("restart").connect([&]{ ++restarts; });
    particle.emitting=false; particle.restart(); particle.restart();
    assert(particle.emitting && restarts==2);
    Node newParent; newParent.position={-4,3,9}; newParent.rotation_degrees={0,-35,0}; newParent.scale={2,3,4};
    Mat4 worldBefore=c->getGlobalTransform(); auto alive=c->lifetime;
    p->removeChild(c);
    assert(c->parent==nullptr && c->lifetime==alive && p->children.empty());
    newParent.addChild(c); c->setGlobalTransform(worldBefore);
    Mat4 worldAfter=c->getGlobalTransform();
    for(int i=0;i<16;++i) assert(std::abs(worldAfter.m[i]-worldBefore.m[i])<.0001f);
    Node label;
    label.text="АБé"; label.visible_characters=1;
    assert(std::abs(label.get_visible_ratio()-1.f/3)<.00001f);
    label.visible_characters=3; assert(label.get_visible_ratio()==1);
    label.visible_characters=-1; label.visible_ratio=.5f;
    assert(label.get_visible_ratio()==.5f);
    assert(localization::select("RU"));
    label.text="START"; label.visible_ratio=1; label.visible_characters=3;
    assert(label.get_visible_ratio()==.5f); // НАЧАТЬ: six visible Unicode letters
    assert(localization::select("EN"));
    Variant nested(Variant::Dictionary{{"rounds",Variant(Variant::Array{Variant(Variant::Dictionary{{"health",2}})})}});
    nested["rounds"][0]["health"] += 1;
    assert(nested["rounds"][0]["health"].asInt()==3);
    Variant reference(p);
    assert(static_cast<Node*>(reference)==p);
    Variant parentReference(&newParent);
    assert(parentReference.get_child_count()==1);
    assert(static_cast<Node*>(parentReference.get_child(0))==c);
    auto deletionList = parentReference.getChildrenArray();
    assert(deletionList.size()==1 && !c->is_queued_for_deletion());
    deletionList[0]->queueFree();
    assert(c->is_queued_for_deletion());
    std::cout << "PASS: live transforms, parent cache invalidation, scene script properties, relative paths and mutable dictionaries\n";
}
