from __future__ import annotations
import os
import asyncio
import subprocess
import typing
import bsdiff4
import shutil
import json

from packaging import tags

import Utils

from NetUtils import NetworkItem, ClientStatus
from worlds import gatoroboto_b_side
from MultiServer import mark_raw

from CommonClient import ClientCommandProcessor, server_loop, gui_enabled, logger, get_base_parser, handle_url_arg
from Utils import is_linux

tracker_loaded = False
try:
    from worlds.tracker.TrackerClient import TrackerGameContext as CommonContext
    tracker_loaded = True
except ModuleNotFoundError:
    from CommonClient import CommonContext as CommonContext

verbose = False

# TODO: A-Side code
class GatoRobotoPath:
    @classmethod
    def steam_install(cls) -> list[str]:
        if is_linux:
            return [os.path.expanduser("~/.local/share/Steam/steamapps/common/GatoRoboto_patch_1_1"),
                    os.path.expanduser("~/.steam/steam/steamapps/common/GatoRoboto_patch_1_1")]  # running w/ proton # TODO: Change to real folder

        # default, Utils.is_windows
        return ["C:\\Program Files (x86)\\Steam\\steamapps\\common\\Gato Roboto",
                "C:\\Program Files\\Steam\\steamapps\\common\\Gato Roboto"]

    @classmethod
    def save_game_folder(cls) -> str:
        if is_linux:
            if os.path.exists("~/.local/share/Steam"):
                return os.path.expanduser("~/.local/share/Steam/steamapps/compatdata/916730/pfx/drive_c/users/steamuser/AppData/Local/GatoRoboto_patch_1_1/")
            else:
                return os.path.expanduser("~/.steam/steam/steamapps/compatdata/916730/pfx/drive_c/users/steamuser/AppData/Local/GatoRoboto_patch_1_1/")

        # default, Utils.is_windows
        return os.path.expandvars(r"%localappdata%/GatoRoboto_patch_1_1")


def print_debug(message):
    """ Handler for any fancy printing shenanigans """
    if verbose:
        logger.info(str(message))

def data_path_folder(path: str):
    import pkgutil
    return pkgutil.get_data(__name__, "data/" + path)

#region File handling functions
def long_file(path):
    """ Creates the full path of the files in the save game folder. """
    return os.path.join(GatoRobotoPath.save_game_folder(), "archipelago", path)


def safe_delete_file(path):
    """ Safely deletes files in the save game folder. """
    if os.path.exists(long_file(path)):
        os.remove(long_file(path))


def overwrite_file(og_path, new_path):
    """ Forcefully and safely rename a file in the save game folder."""
    if os.path.exists(long_file(og_path)):
        safe_delete_file(new_path)
        os.rename(long_file(og_path), long_file(new_path))
#endregion

#region Patch functions
class KnownPatchError(Exception):
    """ Used to raise an exception to cancel patches for known errors. """
    pass


def check_install(steam_install: str = "") -> str:
    """ Checks for the path and modifies the steam install when needed. """
    # Validate file or set to default path
    steam_install = steam_install.strip(" \"")
    if steam_install == "":
        logger.info("[Using default steam directory]")
        for possible_install_location in GatoRobotoPath.steam_install():
            if os.path.exists(possible_install_location):
                steam_install = possible_install_location
                break
    else:
        logger.info("[Using a manual directory]")

    # If not valid folder
    if not os.path.exists(steam_install):
        raise KnownPatchError("ERROR: Cannot find Gato Roboto. Please rerun the command with the correct folder or nothing for the default steam directory.")
    else:
        return steam_install


def unpatch_game(steam_install: str):
    """ Validates the checksum for a vanilla data.win and resets both data.wins to vanilla, if one exists. """

    data_path = os.path.join(steam_install, "data.win")
    copy_path = os.path.join(steam_install, "ArchipelagoData/data.win")

    # If not valid file
    if not os.path.isfile(data_path) and not os.path.isfile(copy_path):
        raise KnownPatchError("ERROR: data.win is missing. Please validate your files.")

    # The most cursed validation system
    error_message = None
    from . import DataWinFile
    data_file = DataWinFile("")
    for validate_path in [data_path, copy_path]:
        try:
            data_file.validate(validate_path)
            error_message = None
            break
        except ValueError:
            error_message = "ERROR: data.win is not vanilla, please validate your files on steam and patch again."
        except FileNotFoundError:
            if error_message is None:
                #error_message = "ERROR: data.win is missing. Please validate your files."
                error_message = "This should not happen. Please report to the dev."

    if error_message is not None:
        raise KnownPatchError(error_message)
    else:
        logger.info("Vanilla data.win found!")

    # Reset both files to be vanilla
    os.makedirs(name=os.path.join(steam_install, "ArchipelagoData"), exist_ok=True)
    for overwrite_path in [data_path, copy_path]:
        if overwrite_path != validate_path:  # TODO: change to path comparison
            if os.path.exists(overwrite_path):
                os.remove(overwrite_path)
            shutil.copy(validate_path, overwrite_path)

def patch_game(steam_install: str):
    def copy_over(source_path, destination_path):
        """ Copies data from the apworld """
        data = data_path_folder(source_path)
        with open(destination_path, "wb") as f:
            f.write(data)

    data_path = os.path.join(steam_install, "data.win")
    #patched_path = os.path.join(steam_install, "ArchipelagoData/data_modded.win") if auto_start else data_path
    patched_path = data_path

    # TODO: make full patch work
    if False:
        copy_over("data.win", data_path)
    else:
        # Write patched game data
        with open(data_path, "rb") as f:
            import pkgutil # data_path is here!
            patched_file: bytes = bsdiff4.patch(f.read(), data_path_folder("patch.bsdiff"))
        with open(patched_path, "wb") as f:
            f.write(patched_file)

    copy_over("warp_pic_ls.png", os.path.join(steam_install, "ArchipelagoData/warp_pic_ls.png"))
    copy_over("warp_pic_nexus.png", os.path.join(steam_install, "ArchipelagoData/warp_pic_nexus.png"))
    copy_over("warp_pic_vents.png", os.path.join(steam_install, "ArchipelagoData/warp_pic_vents.png"))


def auto_start(steam_install: str):
    """ Start the game. """
    exe_path = os.path.join(steam_install, "GatoRoboto.exe")
    if not os.path.isfile(exe_path):
        exe_path = os.path.join(steam_install, "GatoRoboto_patch_1_1.exe")
        if not os.path.isfile(exe_path):
            raise KnownPatchError("ERROR: No known Gato Roboto executible in the install folder")
    # subprocess.Popen([exe_path, "-game", patched_path])
    subprocess.Popen([exe_path])
#endregion

class GatoRobotoCommandProcessor(ClientCommandProcessor):

    @mark_raw
    def _cmd_patch(self, steam_install: str = ""):
        """ Patch the game. """
        try:
            steam_install = check_install(steam_install)
            unpatch_game(steam_install)
            patch_game(steam_install)
            logger.info("Game patched successfully.")
        except KnownPatchError as e:
            logger.info(str(e))
            logger.info("Game failed to patch")
        except Exception as e:
            logger.info(str(e))
            logger.info("An unknown error occurred. Please report to the dev.")

    @mark_raw
    def _cmd_auto_patch(self, steam_install: str = ""):
        """ Patch the game and immediately run it. """
        try:
            steam_install = check_install(steam_install)
            unpatch_game(steam_install)
            patch_game(steam_install)
            logger.info("Game patched successfully.")
        except KnownPatchError as e:
            logger.info(str(e))
            logger.info("Game failed to patch")
        except Exception as e:
            logger.info(str(e))
            logger.info("An unknown error occurred. Please report to the dev.")

        try:
            logger.info("Start game...")
            auto_start(steam_install)
        except KnownPatchError as e:
            logger.info(str(e))
            logger.info("Game failed to start")
        except Exception as e:
            logger.info(str(e))
            logger.info("An unknown error occurred. Please report to the dev.")

    @mark_raw
    def _cmd_unpatch(self, steam_install: str = ""):
        """ Reverts the patch if vanilla file is cached. """
        try:
            steam_install = check_install(steam_install)
            unpatch_game(steam_install)
            logger.info("Game unpatched successfully.")
        except KnownPatchError as e:
            logger.info(str(e))
            logger.info("Game failed to unpatch")
        except Exception as e:
            logger.info(str(e))
            logger.info("An unknown error occurred. Please report to the dev.")

    @mark_raw
    def _cmd_toggle_deathlink(self, mode: str = ""):
        """ Toggle the death link. """
        if mode == "on":
            Utils.async_start(self.ctx.update_death_link(True))
        elif mode == "off":
            Utils.async_start(self.ctx.update_death_link(False))
        else:
            Utils.async_start(self.ctx.update_death_link(not "DeathLink" in self.ctx.tags))


class GatoRobotoContext(CommonContext):
    tags = {"AP"} # Keep bc of UT!
    game = "Gato Roboto B-Side"
    command_processor = GatoRobotoCommandProcessor
    items_handling = 0b111

    def __init__(self, server_address, password):
        super().__init__(server_address, password)
        self.game = "Gato Roboto B-Side"
        self.cur_game_items: list[int] = []
        """ This is used to keep track of all items from the game. """
        self.game_is_initialized: bool = False
        """ This flag depicts wether the game is "connected" and you can send/receive commands. """

    # Do not remove!
    async def server_auth(self, password_requested: bool = False):
            if password_requested and not self.password:
                await super(GatoRobotoContext, self).server_auth(password_requested)
            await self.get_username()
            await self.send_connect()

    def on_package(self, cmd, args):
        super().on_package(cmd, args)

        if cmd == "Connected":
            self.game = self.slot_info[self.slot].game
            print_debug("Setting Game ID")
            # set deathlink mode
            Utils.async_start(self.update_death_link(args["slot_data"].get("deathlink", False))) # Minit mirror
            # send game id (and slot data) for syncing
            if "game_id" not in args["slot_data"]:
                args["slot_data"]["game_id"] = "no-id"
            json_out: dict = args["slot_data"]
            item_in_json: str = json.dumps(json_out, indent=4)
            with open(long_file("tmp_id.json"), 'w') as f:
                f.write(item_in_json)
            overwrite_file("tmp_id.json", "gameid.json")
            self.reconnect_game()

    def on_deathlink(self, data: typing.Dict[str, typing.Any]) -> None:
        super().on_deathlink(data)

        print_debug("Receive Deathlink")
        open(long_file("kill.json"), "a").close() # TODO: Improve deathlink message

    def run_gui(self):
        ui_class = super().make_gui()
        ui_class.logging_pairs = [("Client", "Archipelago")]
        ui_class.base_title = "Gato Roboto B-Side Client"
        self.ui = ui_class(self)
        self.ui_task = asyncio.create_task(self.ui.async_run(), name="UI")

    # TODO: Remove?
    def run_generator(self):
        ...

    async def connection_closed(self):
        self.game_is_initialized = False
        await super().connection_closed()

    async def disconnect(self, allow_autoreconnect: bool = False):
        self.reconnect_game()
        self.locations_checked = set()
        self.finished_game = False
        await super().disconnect()

    def reconnect_game(self):
        """ Custom function; A call to reconnect with the mod. """
        self.game_is_initialized = False
        self.cur_game_items = []
        safe_delete_file("items.json")
        safe_delete_file("init.json")
        print_debug("(Re-)connect to Game")


async def game_watcher(ctx: GatoRobotoContext):
    """ All the communication happens here """
    logger.info("Waiting for Connection to Game")

    while not ctx.exit_event.is_set():
        await asyncio.sleep(0.2)
        # If not connected
        if not (ctx.server and ctx.server.socket):
            ctx.game_is_initialized = False
            await asyncio.sleep(2)
            continue
        current_file_short: str = "outer"
        """ Used in debugging to find the section of the error """
        try:
            # game is not running. disconnect when needed
            current_file_short = "off.json"
            if os.path.exists(long_file(current_file_short)):
                if ctx.game_is_initialized:
                    print_debug(f"Game isn't active anymore {os.path.exists(long_file(current_file_short))}")

                    logger.info("Lost Connection to Game")
                    ctx.reconnect_game()
                    logger.info("Waiting for Connection to Game")
                #continue # rest of code should be skipped
            #else: assume running

            current_file_short = "init.json"
            if os.path.exists(long_file(current_file_short)):
                # if init file exists, read it
                print_debug("Received Init")

                ctx.cur_game_items = []
                with open(long_file(current_file_short), 'r+') as f:
                    items_init: dict = get_clean_game_comms_file(f)

                key: str
                for key in items_init:
                    if key.isnumeric():
                        #print_debug(f"get item {key} {int(items_init[key])} times")
                        for _ in range(int(items_init[key])):
                            ctx.cur_game_items.append(int(key))
                safe_delete_file("req_init.json")
                safe_delete_file("items.json")
                overwrite_file(current_file_short, "init_old.json")
                safe_delete_file(current_file_short)
                ctx.game_is_initialized = True
                logger.info("Connected to Game")
            else:
                # if init file is missing
                if not ctx.game_is_initialized:
                    # if game isn't initialized, request init
                    # game is already running. request another initialize
                    current_file_short = "req_init.json"
                    if not os.path.exists(long_file(current_file_short)):
                        print_debug("Request init")

                        open(long_file(current_file_short), "w").close()
                else:
                    # if game is initialized, do everything else
                    # check for death
                    current_file_short = "death.json"
                    if os.path.exists(long_file(current_file_short)):
                        safe_delete_file(current_file_short)
                        if "DeathLink" in ctx.tags:
                            await ctx.send_death(f"{ctx.auth} is in purrgatory")

                    # watch for received locations from game
                    current_file_short = "locations.json"
                    if os.path.exists(long_file(current_file_short)):
                        print_debug("Received locations")

                        with open(long_file(current_file_short), "r+") as f:
                            locations_in: dict = get_clean_game_comms_file(f)

                        sending = False
                        for key in locations_in:
                            if str(key).isdigit():
                                print_debug(f"Received location {int(key)}")
                                if int(key) in ctx.missing_locations and int(locations_in[str(key)]) > 0:
                                    ctx.locations_checked.add(int(key))
                                    sending = True

                        if sending:
                            await ctx.send_msgs([{"cmd": "LocationChecks", "locations": list(ctx.locations_checked)}])
                        else:
                            safe_delete_file(current_file_short)  # TODO: Test removal
                            print_debug("Finished receiving locations")

                    # handle win send
                    current_file_short = "victory.json"
                    if os.path.exists(long_file(current_file_short)):
                        print_debug("Received Victory")
                        if not ctx.finished_game:
                            await ctx.send_msgs([{"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}])
                            ctx.finished_game = True
                        safe_delete_file(current_file_short)

                    # send items
                    current_file_short = "items.json"
                    if len(ctx.items_received) > 0 and not os.path.exists(long_file(current_file_short)):
                        # turn the list of network items into simple id's
                        cur_item: NetworkItem
                        items_received: list[int] = [int(cur_item.item) for cur_item in ctx.items_received]

                        # for each item with a smaller count send missing
                        for item_check in set(items_received):
                            recv_count = items_received.count(item_check)
                            client_count = ctx.cur_game_items.count(item_check)
                            if recv_count > client_count:

                                ctx.cur_game_items.append(int(item_check))
                                client_count += 1

                                item_in = {
                                    "item": int(item_check),
                                    "item_index": len(ctx.cur_game_items)
                                }
                                #print_debug(f"send item: {item_check} : {recv_count}, {client_count} : {len(ctx.items_received)} {len(ctx.cur_game_items)}")

                                item_in_json: str = json.dumps(item_in, indent=4)
                                with open(long_file("tmp_it.json"), 'w') as f:
                                    f.write(item_in_json)

                                if os.path.exists(long_file("init.json")):
                                    raise RuntimeError()
                                overwrite_file("tmp_it.json", current_file_short)

                                break

        except PermissionError:
            logger.info(f"!!File in \"{current_file_short}\" is locked by another program!!")
            await asyncio.sleep(0.3)
            continue
        except Exception as e:
            logger.info(f"Something else went wrong in \"{current_file_short}\". Exception type {type(e)}")
            await asyncio.sleep(0.3)
            continue

# TODO: A-Side code
def get_clean_game_comms_file(f) -> dict | None:
    content = f.read()

    cleaned_content = content.replace("\x00", "").strip()

    if not cleaned_content.endswith("}"):
        cleaned_content += "}"

    try:
        cleaned_json: dict = json.loads(cleaned_content)
    except json.JSONDecodeError:
        print("Error: Invalid JSON file, unable to fix.")
        return None

    if content != cleaned_content:
        f.seek(0)
        f.truncate()
        f.write(cleaned_content)
        print("JSON file cleaned successfully.")

    return cleaned_json

# Universal Tracker Mirror
async def main(args):
    # Do folder init here
    if not os.path.exists(GatoRobotoPath.save_game_folder()):
        logger.info("Are you sure you have the game installed?")
        os.mkdir(f"{GatoRobotoPath.save_game_folder()}")
    if not os.path.exists(os.path.join(GatoRobotoPath.save_game_folder(), "archipelago")):
        os.mkdir(os.path.join(GatoRobotoPath.save_game_folder(), "archipelago"))

    ctx = GatoRobotoContext(args.connect, args.password)
    ctx.auth = args.name

    ctx.server_task = asyncio.create_task(server_loop(ctx), name="server loop")

    if gui_enabled:
        ctx.run_gui()
    ctx.run_cli()

    ctx.client_task = asyncio.create_task(game_watcher(ctx), name="GatoRobotoProgressionWatcher")

    await ctx.exit_event.wait()
    await ctx.shutdown()

def launch(*args):

    Utils.init_logging("GatoRobotoClient", exception_logger="Client")
    import colorama

    colorama.init()

    parser = get_base_parser(description="Gato Roboto Client, for text interfacing.")
    parser.add_argument("--name", default=None, help="Slot Name to connect as.")
    parser.add_argument("url", nargs="?", help="Archipelago connection url")

    args = handle_url_arg(parser.parse_args(args))

    #colorama.just_fix_windows_console()

    asyncio.run(main(args))
    colorama.deinit()
