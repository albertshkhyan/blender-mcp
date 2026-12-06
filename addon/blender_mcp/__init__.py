"""Blender add-on that lets a local MCP client inspect and edit the open scene."""

import bpy
from bpy.props import BoolProperty, IntProperty, StringProperty

from . import bridge

bl_info = {
    "name": "Blender MCP",
    "author": "albertshkhyan",
    "version": (0, 3, 1),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > MCP",
    "description": "Listen on localhost so an MCP client can inspect and edit the open scene",
    "category": "Interface",
}


class BlenderMCPPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    host: StringProperty(
        name="Host",
        description="Address to listen on. 127.0.0.1 accepts connections only from this computer",
        default=bridge.DEFAULT_HOST,
    )
    port: IntProperty(
        name="Port",
        description="TCP port. The MCP server must use the same port",
        default=bridge.DEFAULT_PORT,
        min=1024,
        max=65535,
    )
    auto_start: BoolProperty(
        name="Start With Blender",
        description="Listen for an MCP client when Blender opens",
        default=True,
    )
    allow_remote: BoolProperty(
        name="Allow Remote",
        description=(
            "Allow an address other than this computer. Anyone who can reach "
            "that address can run Python inside Blender"
        ),
        default=False,
    )

    def draw(self, _context):
        layout = self.layout
        layout.prop(self, "host")
        layout.prop(self, "port")
        layout.prop(self, "auto_start")
        layout.prop(self, "allow_remote")


class BLENDERMCP_OT_start(bpy.types.Operator):
    bl_idname = "blendermcp.start_server"
    bl_label = "Start Server"
    bl_description = "Listen for a local MCP client"

    def execute(self, context):
        if bridge.server_is_running():
            self.report({"INFO"}, "Blender MCP server is already running")
            return {"CANCELLED"}
        prefs = context.preferences.addons[__package__].preferences
        try:
            address = bridge.start_server(
                prefs.host,
                int(prefs.port),
                allow_remote=bool(prefs.allow_remote),
            )
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Blender MCP listening on {address}")
        return {"FINISHED"}


class BLENDERMCP_OT_stop(bpy.types.Operator):
    bl_idname = "blendermcp.stop_server"
    bl_label = "Stop Server"
    bl_description = "Stop listening for an MCP client"

    def execute(self, _context):
        bridge.stop_server()
        self.report({"INFO"}, "Blender MCP server stopped")
        return {"FINISHED"}


class BLENDERMCP_OT_toggle_python(bpy.types.Operator):
    bl_idname = "blendermcp.toggle_python"
    bl_label = "Allow Python"
    bl_description = (
        "Let the MCP client run any Python script inside Blender. "
        "Turns itself off when Blender restarts"
    )

    def execute(self, _context):
        allowed = not bridge.python_allowed()
        bridge.set_python_allowed(allowed)
        self.report({"INFO"}, "MCP Python allowed" if allowed else "MCP Python off")
        return {"FINISHED"}


class BLENDERMCP_OT_copy_token(bpy.types.Operator):
    bl_idname = "blendermcp.copy_token"
    bl_label = "Copy Token"
    bl_description = (
        "Copy the connection token, for an MCP server on another computer "
        "(set it as BLENDER_MCP_TOKEN there)"
    )

    @classmethod
    def poll(cls, _context):
        return bool(bridge.server_token())

    def execute(self, context):
        context.window_manager.clipboard = bridge.server_token()
        self.report({"INFO"}, "Blender MCP token copied")
        return {"FINISHED"}


class BLENDERMCP_PT_panel(bpy.types.Panel):
    bl_label = "Blender MCP"
    bl_idname = "BLENDERMCP_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "MCP"

    def draw(self, context):
        layout = self.layout
        prefs = context.preferences.addons[__package__].preferences
        running = bridge.server_is_running()
        if running:
            layout.label(text=f"Listening on {bridge.server_address()}")
            layout.operator("blendermcp.stop_server", icon="CANCEL")
        else:
            layout.label(text="Server stopped")
            layout.operator("blendermcp.start_server", icon="PLAY")

        allowed = bridge.python_allowed()
        layout.operator(
            "blendermcp.toggle_python",
            text="Allow Python: On" if allowed else "Allow Python: Off",
            icon="UNLOCKED" if allowed else "LOCKED",
            depress=allowed,
        )
        if allowed:
            layout.label(text="The client can run any Python", icon="ERROR")

        column = layout.column()
        column.enabled = not running
        column.prop(prefs, "host")
        column.prop(prefs, "port")
        column.prop(prefs, "auto_start")
        column.prop(prefs, "allow_remote")
        host = prefs.host.strip()
        if prefs.allow_remote and not bridge.is_loopback(host):
            layout.label(text="Remote clients with the token can edit", icon="ERROR")
            layout.operator("blendermcp.copy_token", icon="COPYDOWN")


classes = (
    BlenderMCPPreferences,
    BLENDERMCP_OT_start,
    BLENDERMCP_OT_stop,
    BLENDERMCP_OT_toggle_python,
    BLENDERMCP_OT_copy_token,
    BLENDERMCP_PT_panel,
)


def _auto_start() -> None:
    addon = bpy.context.preferences.addons.get(__package__)
    if addon is None or bridge.server_is_running():
        return None
    prefs = addon.preferences
    if not prefs.auto_start:
        return None
    try:
        bridge.start_server(
            prefs.host,
            int(prefs.port),
            allow_remote=bool(prefs.allow_remote),
        )
    except Exception as exc:
        print(f"Blender MCP: auto-start failed: {exc}")
    return None


def register() -> None:
    bridge.set_python_allowed(False)
    for cls in classes:
        bpy.utils.register_class(cls)
    if not bpy.app.background:
        # persistent: Blender drops other timers when it loads a file, which it
        # does at startup when opened with a .blend.
        bpy.app.timers.register(_auto_start, first_interval=0.5, persistent=True)


def unregister() -> None:
    bridge.stop_server()
    bridge.set_python_allowed(False)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
