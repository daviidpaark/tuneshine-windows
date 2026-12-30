import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, patch, MagicMock

from config import Config, DEFAULT_CONFIG
from hub_client import HubClient
from media_listener import TrackInfo
from generate_icon import generate_square_icon


def setUpModule():
    # Saving settings registers autostart, which must never reach the real registry from a test
    registry = patch.object(Config, "sync_autostart_registry")
    registry.start()
    unittest.addModuleCleanup(registry.stop)


class TestTuneshineWindows(unittest.TestCase):
    def test_config_defaults_and_properties(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_config_path = Path(tmpdir) / "config_props.json"
            config = Config(custom_path=tmp_config_path)
            self.assertTrue(config.hub_url.startswith("http"))
            self.assertTrue(config.enabled)
            self.assertTrue(config.start_in_tray)
            self.assertIn(config.mode, ["hub", "direct"])
            self.assertIsInstance(config.clear_delay, float)
            self.assertEqual(config.service_name, "Spotify")

            # Test hub_url setter stripping trailing slash
            config.hub_url = "http://192.168.1.50:8585/"
            self.assertEqual(config.hub_url, "http://192.168.1.50:8585")

            config.mode = "direct"
            self.assertEqual(config.mode, "direct")

            config.start_in_tray = False
            self.assertFalse(config.start_in_tray)
            config.start_in_tray = True
            self.assertTrue(config.start_in_tray)

            config.clear_delay = 3.5
            self.assertEqual(config.clear_delay, 3.5)

            config.service_name = "Spotify"
            self.assertEqual(config.service_name, "Spotify")

    def test_default_config_path(self):
        from config import get_config_dir, get_config_path
        cdir = get_config_dir()
        cpath = get_config_path()
        self.assertEqual(cpath, cdir / "config.json")
        self.assertTrue(str(cpath).endswith("config.json"))

    def test_config_file_persistence(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_config_path = Path(tmpdir) / "test_config.json"
            cfg1 = Config(custom_path=tmp_config_path)
            cfg1.hub_url = "http://10.0.0.99:9000"
            cfg1.mode = "direct"
            cfg1.enabled = False
            cfg1.start_in_tray = False
            cfg1.clear_delay = 4.0
            cfg1.service_name = "TestPlayer"

            self.assertTrue(tmp_config_path.exists())

            # Load new instance from same file
            cfg2 = Config(custom_path=tmp_config_path)
            self.assertEqual(cfg2.hub_url, "http://10.0.0.99:9000")
            self.assertEqual(cfg2.mode, "direct")
            self.assertFalse(cfg2.enabled)
            self.assertFalse(cfg2.start_in_tray)
            self.assertEqual(cfg2.clear_delay, 4.0)
            self.assertEqual(cfg2.service_name, "TestPlayer")

    def test_webview_api_save_settings(self):
        import tempfile
        from pathlib import Path
        from ui_webview import WebViewApi
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_config_path = Path(tmpdir) / "webview_config.json"
            cfg = Config(custom_path=tmp_config_path)
            client = HubClient(cfg.hub_url, mode=cfg.mode)
            callback_called = False

            def on_changed():
                nonlocal callback_called
                callback_called = True

            api = WebViewApi(cfg, client, on_changed)
            res = api.save_settings({
                "hub_url": "http://192.168.1.200:8585/",
                "mode": "hub",
                "enabled": True,
                "start_in_tray": True,
                "autostart": False,
                "clear_delay": 1.5,
            })
            self.assertTrue(res.get("success"))
            self.assertTrue(callback_called)
            self.assertEqual(cfg.hub_url, "http://192.168.1.200:8585")
            self.assertEqual(cfg.clear_delay, 1.5)
            self.assertTrue(cfg.start_in_tray)

    def test_direct_mode_webp_conversion(self):
        from hub_client import convert_to_tuneshine_webp
        # Create a small dummy 100x100 PNG
        from PIL import Image
        import io
        img = Image.new("RGB", (100, 100), (255, 0, 0))
        png_buf = io.BytesIO()
        img.save(png_buf, format="PNG")
        png_bytes = png_buf.getvalue()

        webp_bytes = convert_to_tuneshine_webp(png_bytes)
        self.assertTrue(len(webp_bytes) > 0)
        self.assertTrue(webp_bytes.startswith(b"RIFF"))

        # Verify output size is 64x64
        with Image.open(io.BytesIO(webp_bytes)) as out_img:
            self.assertEqual(out_img.size, (64, 64))
            self.assertEqual(out_img.format, "WEBP")

    def test_direct_mode_webp_center_crops_non_square(self):
        from hub_client import convert_to_tuneshine_webp
        from PIL import Image
        import io
        # 128x64: red 32px side bands around a green 64x64 center
        img = Image.new("RGB", (128, 64), (255, 0, 0))
        img.paste((0, 255, 0), (32, 0, 96, 64))
        png_buf = io.BytesIO()
        img.save(png_buf, format="PNG")

        with Image.open(io.BytesIO(convert_to_tuneshine_webp(png_buf.getvalue()))) as out_img:
            self.assertEqual(out_img.size, (64, 64))
            self.assertEqual(out_img.getpixel((0, 32))[:3], (0, 255, 0))
            self.assertEqual(out_img.getpixel((63, 32))[:3], (0, 255, 0))

    def test_send_playing_metadata_fields(self):
        async def run_test():
            client = HubClient("http://fake-hub:8585")
            mock_response = MagicMock()
            mock_response.status_code = 200
            client.client.post = AsyncMock(return_value=mock_response)

            await client.send_playing(b"fake-png-bytes", "Song Title", "Artist", "Album")
            meta = json.loads(client.client.post.call_args.kwargs["data"]["metadata"])
            self.assertEqual(meta["trackName"], "Song Title")
            self.assertEqual(meta["albumName"], "Album")

            # Missing album no longer falls back to the track title
            await client.send_playing(b"fake-png-bytes", "Single", "Artist", "")
            meta = json.loads(client.client.post.call_args.kwargs["data"]["metadata"])
            self.assertEqual(meta["trackName"], "Single")
            self.assertEqual(meta["albumName"], "Unknown Album")

            await client.close()

        asyncio.run(run_test())

    def test_direct_mode_holds_artwork_during_sleep(self):
        from PIL import Image
        import io

        async def run_test():
            buf = io.BytesIO()
            Image.new("RGB", (100, 100), (255, 0, 0)).save(buf, format="PNG")
            client = HubClient("http://192.168.1.100", mode="direct")
            client.client.post = AsyncMock(return_value=MagicMock(status_code=200))

            await client.send_playing(buf.getvalue(), "Song Title", "Artist", "Album")
            meta = json.loads(client.client.post.call_args.kwargs["files"]["metadata"][1])
            self.assertIs(meta["showDuringSleep"], False)
            self.assertEqual(meta["trackName"], "Song Title")

            await client.close()

        asyncio.run(run_test())

    def test_track_info_summary(self):
        idle_track = TrackInfo(is_playing=False)
        self.assertEqual(idle_track.summary, "Idle / Paused")

        playing_track = TrackInfo(
            is_playing=True,
            title="Song Title",
            artist="Artist Name",
            album="Album Name",
        )
        self.assertEqual(playing_track.summary, "Song Title - Artist Name")

    def test_tray_icon_generation(self):
        img_idle = generate_square_icon(is_playing=False, is_paused=False)
        self.assertEqual(img_idle.size, (64, 64))

        img_playing = generate_square_icon(is_playing=True, is_paused=False)
        self.assertEqual(img_playing.size, (64, 64))

        img_paused = generate_square_icon(is_playing=False, is_paused=True)
        self.assertEqual(img_paused.size, (64, 64))

        # Same Lucide glyph in every state, tinted per state
        self.assertEqual(img_idle.getchannel("A").tobytes(), img_playing.getchannel("A").tobytes())
        self.assertEqual(img_playing.getpixel((32, 8))[:3], (34, 197, 94))
        self.assertEqual(img_paused.getpixel((32, 8))[:3], (245, 158, 11))
        self.assertEqual(img_idle.getpixel((32, 8))[:3], (212, 212, 216))
        self.assertGreater(img_idle.getpixel((32, 8))[3], 200)
        self.assertEqual(img_idle.getpixel((0, 0))[3], 0)

    def test_hub_client_hash_deduplication(self):
        async def run_test():
            client = HubClient("http://fake-hub:8585")
            dummy_img = b"fake-png-bytes"

            # Mock post method
            mock_response = MagicMock()
            mock_response.status_code = 200
            client.client.post = AsyncMock(return_value=mock_response)

            # First send -> should call client.post
            res1 = await client.send_playing(dummy_img, "Title", "Artist", "Album")
            self.assertTrue(res1)
            self.assertEqual(client.client.post.call_count, 1)

            # Second identical send -> should deduplicate without network call
            res2 = await client.send_playing(dummy_img, "Title", "Artist", "Album")
            self.assertTrue(res2)
            self.assertEqual(client.client.post.call_count, 1)

            # Test send_heartbeat while playing in hub mode
            client.client.post = AsyncMock(return_value=mock_response)
            res_hb = await client.send_heartbeat()
            self.assertTrue(res_hb)
            self.assertEqual(client.client.post.call_count, 1)
            # Verify URL called was /heartbeat
            called_url = client.client.post.call_args[0][0]
            self.assertTrue(called_url.endswith("/heartbeat"))

            # Send stopped
            client.client.delete = AsyncMock(return_value=mock_response)
            res_stop = await client.send_stopped()
            self.assertTrue(res_stop)
            self.assertEqual(client.client.delete.call_count, 1)
            self.assertFalse(client.is_currently_playing)

            # Any 2xx counts as stopped, not only 200
            client.is_currently_playing = True
            no_content = MagicMock()
            no_content.status_code = 204
            client.client.delete = AsyncMock(return_value=no_content)
            self.assertTrue(await client.send_stopped())
            self.assertFalse(client.is_currently_playing)

            # send_heartbeat while stopped should return True without network call
            client.client.post = AsyncMock()
            res_hb_idle = await client.send_heartbeat()
            self.assertTrue(res_hb_idle)
            client.client.post.assert_not_called()

            await client.close()

        asyncio.run(run_test())

    def test_heartbeat_ignored_resets_playing_state(self):
        async def run_test():
            client = HubClient("http://fake-hub:8585")
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {"status": "ignored", "active_source": None}
            client.client.post = AsyncMock(return_value=mock_response)

            await client.send_playing(b"fake-png-bytes", "Title", "Artist", "Album")
            self.assertTrue(client.is_currently_playing)

            self.assertFalse(await client.send_heartbeat())
            self.assertFalse(client.is_currently_playing)
            self.assertIsNone(client.last_sent_hash)

            # Same track is pushed again instead of being deduplicated
            await client.send_playing(b"fake-png-bytes", "Title", "Artist", "Album")
            self.assertEqual(client.client.post.call_count, 3)

            await client.close()

        asyncio.run(run_test())

    def test_send_stopped_sync(self):
        client = HubClient("http://192.168.1.100:8585", mode="hub")
        client.is_currently_playing = True

        mock_resp = MagicMock()
        mock_resp.status_code = 200

        with patch("httpx.Client.delete", return_value=mock_resp) as mock_delete:
            res = client.send_stopped_sync()
            self.assertTrue(res)
            self.assertFalse(client.is_currently_playing)
            mock_delete.assert_called_once_with("http://192.168.1.100:8585/image", params={"source": "windows"})

        # When already stopped, returns True without HTTP call
        with patch("httpx.Client.delete") as mock_delete:
            res = client.send_stopped_sync()
            self.assertTrue(res)
            mock_delete.assert_not_called()

    def test_friendly_app_names(self):
        from config import get_friendly_app_name
        self.assertEqual(get_friendly_app_name("Spotify.exe"), "Spotify")
        self.assertEqual(get_friendly_app_name("spotify"), "Spotify")
        self.assertEqual(get_friendly_app_name("AppleInc.AppleMusicWin_8wekyb3d8bbwe!App"), "Apple Music")
        self.assertEqual(get_friendly_app_name("vlc.exe"), "VLC Media Player")
        self.assertEqual(get_friendly_app_name("foobar2000.exe"), "foobar2000")
        self.assertEqual(get_friendly_app_name("tidal.exe"), "TIDAL")
        self.assertEqual(get_friendly_app_name("cider.exe"), "Cider (Apple Music)")
        self.assertEqual(get_friendly_app_name("my_custom_player.exe"), "My Custom Player")
        self.assertEqual(get_friendly_app_name("com.deezer.deezer-desktop"), "Deezer")
        self.assertEqual(get_friendly_app_name("deezer"), "Deezer")
        self.assertEqual(get_friendly_app_name("deezer.exe"), "Deezer")
        self.assertEqual(get_friendly_app_name("musicbee.exe"), "MusicBee")

    def test_config_filter_logic(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_config_path = Path(tmpdir) / "filter_config.json"
            cfg = Config(custom_path=tmp_config_path)

            self.assertEqual(cfg.filter_mode, "off")
            self.assertEqual(cfg.blacklist, [])
            self.assertEqual(cfg.whitelist, [])
            self.assertEqual(cfg.blocked_apps, [])
            self.assertEqual(cfg.allowed_apps, [])
            self.assertEqual(cfg.detected_apps, {})

            # In 'off' mode, all apps are allowed
            self.assertTrue(cfg.is_app_allowed("Spotify.exe"))
            self.assertTrue(cfg.is_app_allowed("chrome.exe"))

            # Test Block Mode (alias Blacklist)
            cfg.filter_mode = "block"
            cfg.blocked_apps = ["chrome.exe", "msedge.exe"]
            self.assertTrue(cfg.is_app_allowed("Spotify.exe"))
            self.assertTrue(cfg.is_app_allowed("foobar2000.exe"))
            self.assertFalse(cfg.is_app_allowed("chrome.exe"))
            self.assertFalse(cfg.is_app_allowed("CHROME.EXE"))
            self.assertFalse(cfg.is_app_allowed("chrome"))
            self.assertFalse(cfg.is_app_allowed("msedge.exe"))

            # Test Allow Mode (alias Whitelist)
            cfg.filter_mode = "allow"
            cfg.allowed_apps = ["Spotify.exe", "AppleInc.AppleMusicWin_8wekyb3d8bbwe!App"]
            self.assertTrue(cfg.is_app_allowed("Spotify.exe"))
            self.assertTrue(cfg.is_app_allowed("spotify"))
            self.assertTrue(cfg.is_app_allowed("AppleInc.AppleMusicWin_8wekyb3d8bbwe!App"))
            self.assertFalse(cfg.is_app_allowed("chrome.exe"))
            self.assertFalse(cfg.is_app_allowed("vlc.exe"))

    def test_app_registration_and_state_management(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_config_path = Path(tmpdir) / "reg_config.json"
            cfg = Config(custom_path=tmp_config_path)

            # Register apps
            is_new = cfg.register_detected_app("Spotify.exe")
            self.assertTrue(is_new)
            self.assertIn("Spotify.exe", cfg.detected_apps)
            self.assertEqual(cfg.detected_apps["Spotify.exe"]["display_name"], "Spotify")

            # Duplicate registration should not be marked as new
            is_new2 = cfg.register_detected_app("Spotify.exe")
            self.assertFalse(is_new2)

            # Set filter state: allow
            cfg.set_app_filter_state("Spotify.exe", "allow")
            self.assertIn("Spotify.exe", cfg.allowed_apps)
            self.assertNotIn("Spotify.exe", cfg.blocked_apps)

            # Set filter state: block
            cfg.set_app_filter_state("chrome.exe", "block")
            self.assertIn("chrome.exe", cfg.blocked_apps)
            self.assertNotIn("chrome.exe", cfg.allowed_apps)
            self.assertIn("chrome.exe", cfg.detected_apps)

            # Change to neutral
            cfg.set_app_filter_state("chrome.exe", "neutral")
            self.assertNotIn("chrome.exe", cfg.blocked_apps)
            self.assertNotIn("chrome.exe", cfg.allowed_apps)

            # Remove app
            cfg.remove_detected_app("Spotify.exe")
            self.assertNotIn("Spotify.exe", cfg.detected_apps)
            self.assertNotIn("Spotify.exe", cfg.allowed_apps)

    def test_webview_filter_api(self):
        import tempfile
        from pathlib import Path
        from ui_webview import WebViewApi
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_config_path = Path(tmpdir) / "wv_filter_config.json"
            cfg = Config(custom_path=tmp_config_path)
            client = HubClient(cfg.hub_url, mode=cfg.mode)
            changed_count = 0

            def on_changed():
                nonlocal changed_count
                changed_count += 1

            api = WebViewApi(cfg, client, on_changed)

            # Set filter mode
            res = api.set_filter_mode("block")
            self.assertTrue(res["success"])
            self.assertEqual(cfg.filter_mode, "block")
            self.assertEqual(changed_count, 1)

            # Add custom app
            res_add = api.add_custom_app("cider.exe")
            self.assertTrue(res_add["success"])
            self.assertIn("cider.exe", cfg.detected_apps)
            self.assertEqual(changed_count, 2)

            # Set filter state via API
            res_state = api.set_app_filter_state("cider.exe", "allow")
            self.assertTrue(res_state["success"])
            self.assertIn("cider.exe", cfg.allowed_apps)
            self.assertEqual(changed_count, 3)

            # Remove app via API
            res_rem = api.remove_app("cider.exe")
            self.assertTrue(res_rem["success"])
            self.assertNotIn("cider.exe", cfg.detected_apps)
            self.assertEqual(changed_count, 4)

            # Initial state should include filter keys
            init_state = api.get_initial_state()
            self.assertIn("filter_mode", init_state["config"])
            self.assertIn("whitelist", init_state["config"])
            self.assertIn("blacklist", init_state["config"])
            self.assertIn("allowed_apps", init_state["config"])
            self.assertIn("blocked_apps", init_state["config"])
            self.assertIn("detected_apps", init_state["config"])

            # Test that saving general settings does not wipe existing blacklist/whitelist
            cfg.set_app_filter_state("plezy.exe", "block")
            self.assertIn("plezy.exe", cfg.blocked_apps)
            res_save = api.save_settings({
                "hub_url": "http://192.168.1.100:8585",
                "mode": "hub",
                "enabled": True,
                "start_in_tray": True,
                "autostart": True,
                "clear_delay": 2.0,
                "filter_mode": "block",
            })
            self.assertTrue(res_save["success"])
            self.assertIn("plezy.exe", cfg.blocked_apps)
            self.assertFalse(cfg.is_app_allowed("plezy.exe"))
            self.assertFalse(cfg.is_app_allowed("Plezy.exe"))
            self.assertFalse(cfg.is_app_allowed("plezy"))

    def test_media_listener_filter_callbacks(self):
        import tempfile
        from pathlib import Path
        from media_listener import MediaListener
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_config_path = Path(tmpdir) / "ml_filter_config.json"
            cfg = Config(custom_path=tmp_config_path)
            apps_changed_called = False

            def on_apps_changed():
                nonlocal apps_changed_called
                apps_changed_called = True

            async def dummy_update(track):
                pass

            listener = MediaListener(
                on_update=dummy_update,
                config=cfg,
                on_detected_apps_changed=on_apps_changed,
            )

            # Registering app through listener
            listener._register_app_if_new("plezy.exe")
            self.assertTrue(apps_changed_called)
            self.assertIn("plezy.exe", cfg.detected_apps)

    def test_uwp_and_app_matching(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_config_path = Path(tmpdir) / "uwp_config.json"
            cfg = Config(custom_path=tmp_config_path)

            # Block mode test
            cfg.filter_mode = "block"
            cfg.blocked_apps = ["plezy.exe", "Plex.exe"]
            self.assertFalse(cfg.is_app_allowed("plezy.exe"))
            self.assertFalse(cfg.is_app_allowed("Plezy"))
            self.assertFalse(cfg.is_app_allowed("plex.exe"))
            self.assertTrue(cfg.is_app_allowed("Spotify.exe"))
            self.assertTrue(cfg.is_app_allowed("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"))

            # Allow mode test with UWP app ID matching exe rule
            cfg.filter_mode = "allow"
            cfg.allowed_apps = ["Spotify.exe", "AppleInc.AppleMusicWin_8wekyb3d8bbwe!App"]
            self.assertTrue(cfg.is_app_allowed("Spotify.exe"))
            self.assertTrue(cfg.is_app_allowed("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"))
            self.assertTrue(cfg.is_app_allowed("AppleInc.AppleMusicWin_8wekyb3d8bbwe!App"))
            self.assertFalse(cfg.is_app_allowed("plezy.exe"))
            self.assertFalse(cfg.is_app_allowed("chrome.exe"))

            # Reverse-domain app ID isolation (e.g. Deezer vs Riot Games should not collide on 'com' or 'desktop')
            from config import match_app_names
            self.assertFalse(match_app_names("com.deezer.deezer-desktop", "com.riotgames.RiotGames.RiotClient"))
            self.assertFalse(match_app_names("com.riotgames.RiotGames.RiotClient", "com.deezer.deezer-desktop"))
            self.assertFalse(match_app_names("com.spotify.client", "com.videolan.vlc"))
            self.assertFalse(match_app_names("slack-desktop.exe", "com.deezer.deezer-desktop"))
            self.assertTrue(match_app_names("deezer", "com.deezer.deezer-desktop"))
            self.assertTrue(match_app_names("com.deezer.deezer-desktop", "com.deezer.deezer-desktop"))
        # Apps that only share a name fragment, a publisher prefix or a publisher hash are different apps
        self.assertFalse(match_app_names("plex.exe", "plexamp.exe"))
        self.assertFalse(match_app_names(
            "Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic",
            "Microsoft.ZuneVideo_8wekyb3d8bbwe!Microsoft.ZuneVideo",
        ))
        self.assertFalse(match_app_names(
            "AppleInc.AppleMusicWin_nzyj5cx40ttqa!App",
            "AppleInc.AppleTVWin_nzyj5cx40ttqa!App",
        ))
        self.assertTrue(match_app_names("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify", "Spotify.exe"))

    def test_listener_session_priority_and_selection(self):
        import tempfile
        from pathlib import Path
        from media_listener import MediaListener, STATUS_PLAYING
        import winrt.windows.media.control as wmc

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_config_path = Path(tmpdir) / "priority_config.json"
            cfg = Config(custom_path=tmp_config_path)
            cfg.filter_mode = "block"
            cfg.blocked_apps = ["plezy.exe"]

            updates = []
            async def on_update(track):
                updates.append(track)

            listener = MediaListener(on_update=on_update, config=cfg)
            listener._running = True

            # Create mock session factory
            def make_mock_session(app_id, is_playing, title, artist):
                mock_s = MagicMock()
                mock_s.source_app_user_model_id = app_id
                mock_pb = MagicMock()
                mock_pb.playback_status = STATUS_PLAYING if is_playing else wmc.GlobalSystemMediaTransportControlsSessionPlaybackStatus.PAUSED
                mock_s.get_playback_info.return_value = mock_pb

                mock_props = MagicMock()
                mock_props.title = title
                mock_props.artist = artist
                mock_props.album_title = "Test Album"
                mock_props.thumbnail = None
                mock_s.try_get_media_properties_async = AsyncMock(return_value=mock_props)
                return mock_s

            plezy_session = make_mock_session("plezy.exe", is_playing=True, title="Co-Pilot", artist="The Shield")
            spotify_session = make_mock_session("Spotify.exe", is_playing=True, title="Song A", artist="Artist A")

            # Mock session manager
            mock_mgr = MagicMock()
            listener.manager = mock_mgr

            # Scenario 1: Both Plezy (blocked, playing) and Spotify (allowed, playing) active
            mock_mgr.get_current_session.return_value = plezy_session
            mock_mgr.get_sessions.return_value = [plezy_session, spotify_session]

            asyncio.run(listener.check_current_media(trigger="test1"))
            self.assertEqual(len(updates), 1)
            self.assertEqual(updates[-1].app_id, "Spotify.exe")
            self.assertTrue(updates[-1].is_playing)
            self.assertEqual(updates[-1].title, "Song A")
            self.assertFalse(updates[-1].is_blocked)

            # Scenario 2: Spotify is PAUSED, Plezy is PLAYING (blocked)
            # Spotify (allowed paused) should take precedence over showing blocked Plezy
            spotify_paused = make_mock_session("Spotify.exe", is_playing=False, title="Song B", artist="Artist B")
            mock_mgr.get_sessions.return_value = [plezy_session, spotify_paused]
            listener.invalidate_state()

            asyncio.run(listener.check_current_media(trigger="test2"))
            self.assertEqual(updates[-1].app_id, "Spotify.exe")
            self.assertFalse(updates[-1].is_playing)
            self.assertEqual(updates[-1].title, "Song B")
            self.assertFalse(updates[-1].is_blocked)

            # Scenario 3: Only Plezy (blocked, playing) is active
            mock_mgr.get_current_session.return_value = plezy_session
            mock_mgr.get_sessions.return_value = [plezy_session]
            listener.invalidate_state()

            asyncio.run(listener.check_current_media(trigger="test3"))
            self.assertEqual(updates[-1].app_id, "plezy.exe")
            self.assertFalse(updates[-1].is_playing)
            self.assertTrue(updates[-1].is_blocked)
            # Scenario 5: Closed sessions should be ignored
            chrome_closed = make_mock_session("chrome.exe", is_playing=False, title="YouTube", artist="")
            chrome_closed.get_playback_info.return_value.playback_status = wmc.GlobalSystemMediaTransportControlsSessionPlaybackStatus.CLOSED
            mock_mgr.get_sessions.return_value = [chrome_closed, spotify_paused]
            listener.invalidate_state()

            asyncio.run(listener.check_current_media(trigger="test5"))
            self.assertEqual(updates[-1].app_id, "Spotify.exe")
            self.assertEqual(updates[-1].title, "Song B")

    def test_delayed_artwork_arrival(self):
        import tempfile
        from pathlib import Path
        from media_listener import MediaListener, STATUS_PLAYING
        import winrt.windows.media.control as wmc

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_config_path = Path(tmpdir) / "art_config.json"
            cfg = Config(custom_path=tmp_config_path)

            updates = []
            async def on_update(track):
                updates.append(track)

            listener = MediaListener(on_update=on_update, config=cfg)
            listener._running = True

            mock_s = MagicMock()
            mock_s.source_app_user_model_id = "Spotify.exe"
            mock_pb = MagicMock()
            mock_pb.playback_status = STATUS_PLAYING
            mock_s.get_playback_info.return_value = mock_pb

            # Stage 1: Song starts with title and artist, but thumbnail is None
            mock_props = MagicMock()
            mock_props.title = "Song With Delayed Art"
            mock_props.artist = "Artist Name"
            mock_props.album_title = "Album"
            mock_props.thumbnail = None
            mock_s.try_get_media_properties_async = AsyncMock(return_value=mock_props)

            mock_mgr = MagicMock()
            mock_mgr.get_current_session.return_value = mock_s
            mock_mgr.get_sessions.return_value = [mock_s]
            listener.manager = mock_mgr

            asyncio.run(listener.check_current_media(trigger="art_stage1"))
            self.assertEqual(len(updates), 1)
            self.assertIsNone(updates[-1].thumbnail_bytes)

            # Stage 2: 100ms later, thumbnail becomes available
            mock_thumb_ref = MagicMock()
            mock_props.thumbnail = mock_thumb_ref
            listener._read_thumbnail = AsyncMock(return_value=b"fake_jpeg_bytes")

            # Even though state_key is identical, it must emit update because art arrived!
            asyncio.run(listener.check_current_media(trigger="art_stage2"))
            self.assertEqual(len(updates), 2)
            self.assertEqual(updates[-1].thumbnail_bytes, b"fake_jpeg_bytes")

    def test_stale_artwork_replaced_after_properties_event(self):
        import tempfile
        from pathlib import Path
        from media_listener import MediaListener, STATUS_PLAYING

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Config(custom_path=Path(tmpdir) / "stale_config.json")

            updates = []
            async def on_update(track):
                updates.append(track)

            listener = MediaListener(on_update=on_update, config=cfg)
            listener._running = True

            mock_s = MagicMock()
            mock_s.source_app_user_model_id = "Spotify.exe"
            mock_pb = MagicMock()
            mock_pb.playback_status = STATUS_PLAYING
            mock_s.get_playback_info.return_value = mock_pb
            mock_props = MagicMock()
            mock_props.title = "New Song"
            mock_props.artist = "Artist"
            mock_props.album_title = "New Album"
            mock_props.thumbnail = MagicMock()
            mock_s.try_get_media_properties_async = AsyncMock(return_value=mock_props)
            mock_mgr = MagicMock()
            mock_mgr.get_current_session.return_value = mock_s
            mock_mgr.get_sessions.return_value = [mock_s]
            listener.manager = mock_mgr

            # Title switched first while the player still exposes the previous album's art
            listener._read_thumbnail = AsyncMock(return_value=b"old_album_art")
            asyncio.run(listener.check_current_media(trigger="props_changed"))
            self.assertEqual(updates[-1].thumbnail_bytes, b"old_album_art")

            # A poll without a properties event reuses the cached art
            listener._read_thumbnail = AsyncMock(return_value=b"new_album_art")
            asyncio.run(listener.check_current_media(trigger="loop"))
            self.assertEqual(len(updates), 1)
            listener._read_thumbnail.assert_not_called()

            # The artwork update event re-reads the thumbnail and emits the new art
            listener._on_media_properties_changed(None, None)
            asyncio.run(listener.check_current_media(trigger="props_changed"))
            self.assertEqual(len(updates), 2)
            self.assertEqual(updates[-1].thumbnail_bytes, b"new_album_art")

            # Re-reading identical art emits nothing
            listener._on_media_properties_changed(None, None)
            asyncio.run(listener.check_current_media(trigger="props_changed"))
            self.assertEqual(len(updates), 2)

            # A properties event from another app does not re-read Spotify's thumbnail
            other = MagicMock()
            other.source_app_user_model_id = "Chrome"
            listener._read_thumbnail = AsyncMock(return_value=b"new_album_art")
            listener._on_media_properties_changed(other, None)
            asyncio.run(listener.check_current_media(trigger="props_changed"))
            listener._read_thumbnail.assert_not_called()

            # Spotify's own event does
            listener._on_media_properties_changed(mock_s, None)
            asyncio.run(listener.check_current_media(trigger="props_changed"))
            listener._read_thumbnail.assert_awaited_once()

    @staticmethod
    def _app(**config):
        """The app's sync logic without its window, tray, media listener or exit hooks."""
        from main import TuneshineWindowsApp
        app = TuneshineWindowsApp.__new__(TuneshineWindowsApp)
        app.config = MagicMock(**{"enabled": True, "clear_delay": 0.0, "service_name": "Spotify", **config})
        app.hub_client = HubClient("http://fake-hub:8585")
        app.dashboard, app.tray, app.listener = MagicMock(), MagicMock(), MagicMock()
        app.listener.check_current_media = AsyncMock()
        app._loop = asyncio.get_running_loop()
        app._clear_timer_task = app._retry_handle = None
        return app

    PLAYING = dict(is_playing=True, title="Title", artist="Artist", album="Album", thumbnail_bytes=b"png", app_id="Spotify.exe")

    def test_failed_stop_is_retried_without_heartbeats(self):
        async def run_test():
            app = self._app()
            ok, bad = MagicMock(status_code=200), MagicMock(status_code=503, text="")
            app.hub_client.client.post = AsyncMock(return_value=ok)
            app.hub_client.client.delete = AsyncMock(side_effect=[bad, bad, ok])
            await app.on_media_update(TrackInfo(**self.PLAYING))
            with patch("main.PUSH_RETRY_SECONDS", 0.05):
                await app.on_media_update(TrackInfo(**{**self.PLAYING, "is_playing": False}))
                await asyncio.sleep(0.02)
                posts = app.hub_client.client.post.await_count
                await app.hub_client.send_heartbeat()
                self.assertEqual(app.hub_client.client.post.await_count, posts)
                await asyncio.wait_for(app._clear_timer_task, 2)
            self.assertEqual(app.hub_client.client.delete.await_count, 3)
            self.assertFalse(app.hub_client.is_currently_playing)
            await app.hub_client.close()

        asyncio.run(run_test())

    def test_resuming_after_a_failed_stop_sends_the_track_again(self):
        async def run_test():
            app = self._app()
            app.hub_client.client.post = AsyncMock(return_value=MagicMock(status_code=200))
            app.hub_client.client.delete = AsyncMock(return_value=MagicMock(status_code=503, text=""))
            await app.on_media_update(TrackInfo(**self.PLAYING))
            await app.on_media_update(TrackInfo(**{**self.PLAYING, "is_playing": False}))
            await asyncio.sleep(0.02)
            await app.on_media_update(TrackInfo(**self.PLAYING))
            self.assertEqual(app.hub_client.client.post.await_count, 2)
            await asyncio.sleep(0)
            self.assertTrue(app._clear_timer_task.cancelled())
            await app.hub_client.close()

        asyncio.run(run_test())

    def test_turning_sync_off_clears_the_display(self):
        async def run_test():
            for turn_off in (
                lambda app: app.on_toggle_enabled(False),
                lambda app: (setattr(app.config, "enabled", False), app.on_config_changed()),
            ):
                app = self._app()
                app.hub_client.client.post = AsyncMock(return_value=MagicMock(status_code=200))
                app.hub_client.client.delete = AsyncMock(return_value=MagicMock(status_code=200))
                await app.on_media_update(TrackInfo(**self.PLAYING))
                turn_off(app)
                await asyncio.sleep(0.05)
                app.hub_client.client.delete.assert_awaited_once()
                self.assertFalse(app.hub_client.is_currently_playing)
                await app.hub_client.close()

        asyncio.run(run_test())

    def test_turning_sync_off_during_an_upload_clears_the_display(self):
        async def run_test():
            app = self._app()

            async def slow_post(*args, **kwargs):
                app.config.enabled = False
                return MagicMock(status_code=200)

            app.hub_client.client.post = slow_post
            app.hub_client.client.delete = AsyncMock(return_value=MagicMock(status_code=200))
            await app.on_media_update(TrackInfo(**self.PLAYING))
            await asyncio.sleep(0.05)
            app.hub_client.client.delete.assert_awaited_once()
            await app.hub_client.close()

        asyncio.run(run_test())

    def test_changing_target_clears_the_old_one_first(self):
        async def run_test():
            client = HubClient("http://192.168.1.100:8585", mode="hub")
            calls = []

            def respond(verb):
                async def call(url, **kwargs):
                    calls.append((verb, url, kwargs.get("params")))
                    return MagicMock(status_code=200)
                return call

            client.client.post, client.client.delete = respond("POST"), respond("DELETE")
            art = generate_square_icon(size=64)
            import io
            buf = io.BytesIO()
            art.save(buf, format="PNG")
            await client.send_playing(buf.getvalue(), "Title", "Artist", "Album")

            client.update_url("http://192.168.1.100:8585", mode="hub")
            self.assertTrue(client.is_currently_playing, "saving an unrelated setting keeps the session")

            client.update_url("http://192.168.1.50", mode="direct")
            await client.send_playing(buf.getvalue(), "Title", "Artist", "Album")
            self.assertEqual(calls[1:], [
                ("DELETE", "http://192.168.1.100:8585/image", {"source": "windows"}),
                ("POST", "http://192.168.1.50/image", None),
            ])

            # Nothing playing any more: a stop still clears the target left behind
            client.update_url("http://192.168.1.100:8585", mode="hub")
            await client.send_stopped()
            self.assertEqual(calls[3:], [("DELETE", "http://192.168.1.50/image", None)])
            await client.close()

        asyncio.run(run_test())

    def test_unblocking_removes_rules_with_another_spelling(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Config(custom_path=Path(tmpdir) / "config.json")
            cfg.filter_mode = "block"
            cfg.blocked_apps = ["Spotify", "vlc.exe"]
            cfg.set_app_filter_state("Spotify.exe", "neutral")
            self.assertTrue(cfg.is_app_allowed("Spotify.exe"))
            self.assertEqual(cfg.blocked_apps, ["vlc.exe"])

    def test_dashboard_keeps_a_zero_clear_delay(self):
        import ui_webview
        self.assertIn("init.config.clear_delay ?? 2.0", ui_webview.HTML_TEMPLATE)

    def test_hub_source_param_only_in_hub_mode(self):
        self.assertEqual(HubClient("http://hub:8585", mode="hub")._hub_params, {"source": "windows"})
        self.assertIsNone(HubClient("http://192.168.1.100", mode="direct")._hub_params)

    def test_dashboard_encodes_artwork_lazily(self):
        import tempfile
        from pathlib import Path
        from ui_webview import WebviewDashboard
        from media_listener import TrackInfo

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Config(custom_path=Path(tmpdir) / "ui_config.json")
            dashboard = WebviewDashboard(cfg, HubClient("http://hub:8585"), lambda: None)
            track = TrackInfo(is_playing=True, title="Song", thumbnail_bytes=b"art")

            with patch("ui_webview.base64.b64encode", wraps=__import__("base64").b64encode) as encode:
                # Hidden dashboard: no encoding
                dashboard.update_media(track)
                encode.assert_not_called()

                # Payload built on demand and cached for the same track
                self.assertEqual(dashboard.api.latest_track_dict["art_b64"], "YXJ0")
                self.assertEqual(dashboard.api.latest_track_dict["title"], "Song")
                encode.assert_called_once()

    def test_config_save_is_atomic(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "atomic_config.json"
            cfg = Config(custom_path=path)
            cfg.service_name = "Tidal"

            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["service_name"], "Tidal")
            self.assertFalse(path.with_name(path.name + ".tmp").exists())

            # Defaults are copied, so one instance cannot mutate another's lists
            cfg.data["ignored_apps"].append("x.exe")
            self.assertNotIn("x.exe", DEFAULT_CONFIG["ignored_apps"])

            # A failed swap keeps the old file and removes the temp file
            with patch("config.os.replace", side_effect=PermissionError("locked")), patch("config.time.sleep"):
                cfg.service_name = "Apple Music"
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["service_name"], "Tidal")
            self.assertFalse(path.with_name(path.name + ".tmp").exists())

    def test_ignored_apps_removal_and_restoration(self):
        import tempfile
        from pathlib import Path
        from ui_webview import WebViewApi

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_config_path = Path(tmpdir) / "ignore_config.json"
            cfg = Config(custom_path=tmp_config_path)
            client = HubClient(cfg.hub_url, mode=cfg.mode)

            changed = False
            def on_changed():
                nonlocal changed
                changed = True

            api = WebViewApi(cfg, client, on_changed)

            # 1. Register some apps
            cfg.register_detected_app("MSTeams_8wekyb3d8bbwe!MSTeams")
            cfg.register_detected_app("Spotify.exe")
            cfg.register_detected_app("RiotClientServices.exe")
            self.assertIn("Spotify.exe", cfg.detected_apps)
            self.assertIn("MSTeams_8wekyb3d8bbwe!MSTeams", cfg.detected_apps)

            # 2. Remove unwanted background apps via API
            res = api.remove_app("MSTeams_8wekyb3d8bbwe!MSTeams")
            self.assertTrue(res["success"])
            self.assertNotIn("MSTeams_8wekyb3d8bbwe!MSTeams", cfg.detected_apps)
            self.assertTrue(cfg.is_app_ignored("MSTeams_8wekyb3d8bbwe!MSTeams"))
            self.assertIn("MSTeams_8wekyb3d8bbwe!MSTeams", res["ignored_apps"])

            # 3. Attempt to re-register the ignored app (as media_listener would during scan)
            is_new = cfg.register_detected_app("MSTeams_8wekyb3d8bbwe!MSTeams")
            self.assertFalse(is_new)
            self.assertNotIn("MSTeams_8wekyb3d8bbwe!MSTeams", cfg.detected_apps)

            # 4. Also verify is_app_allowed blocks ignored apps regardless of filter mode
            cfg.filter_mode = "off"
            self.assertFalse(cfg.is_app_allowed("MSTeams_8wekyb3d8bbwe!MSTeams"))
            self.assertTrue(cfg.is_app_allowed("Spotify.exe"))

            # 5. Restore app
            res_restore = api.restore_app("MSTeams_8wekyb3d8bbwe!MSTeams")
            self.assertTrue(res_restore["success"])
            self.assertFalse(cfg.is_app_ignored("MSTeams_8wekyb3d8bbwe!MSTeams"))
            self.assertIn("MSTeams_8wekyb3d8bbwe!MSTeams", cfg.detected_apps)
            self.assertTrue(cfg.is_app_allowed("MSTeams_8wekyb3d8bbwe!MSTeams"))

            # 6. Verify reverse-domain apps (e.g. Deezer vs Riot Games) do not link or delete each other
            cfg.register_detected_app("com.deezer.deezer-desktop")
            cfg.register_detected_app("com.riotgames.RiotGames.RiotClient")
            cfg.set_app_filter_state("com.deezer.deezer-desktop", "allow")
            self.assertIn("com.deezer.deezer-desktop", cfg.detected_apps)
            self.assertIn("com.riotgames.RiotGames.RiotClient", cfg.detected_apps)
            self.assertIn("com.deezer.deezer-desktop", cfg.allowed_apps)

            res_remove_riot = api.remove_app("com.riotgames.RiotGames.RiotClient")
            self.assertTrue(res_remove_riot["success"])
            self.assertNotIn("com.riotgames.RiotGames.RiotClient", cfg.detected_apps)
            self.assertIn("com.riotgames.RiotGames.RiotClient", cfg.ignored_apps)
            # Deezer must remain intact and allowed
            self.assertIn("com.deezer.deezer-desktop", cfg.detected_apps)
            self.assertIn("com.deezer.deezer-desktop", cfg.allowed_apps)
            self.assertFalse(cfg.is_app_ignored("com.deezer.deezer-desktop"))
            self.assertTrue(cfg.is_app_allowed("com.deezer.deezer-desktop"))

    def test_media_listener_session_event_attachment_and_cleanup(self):
        import tempfile
        from pathlib import Path
        from media_listener import MediaListener, STATUS_PLAYING

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Config(custom_path=Path(tmpdir) / "cfg.json")
            listener = MediaListener(on_update=AsyncMock(), config=cfg)
            listener._running = True

            session1 = MagicMock()
            session1.source_app_user_model_id = "Spotify.exe"
            session1.get_playback_info.return_value.playback_status = STATUS_PLAYING
            token1_p = MagicMock()
            token1_pb = MagicMock()
            session1.add_media_properties_changed.return_value = token1_p
            session1.add_playback_info_changed.return_value = token1_pb

            session2 = MagicMock()
            session2.source_app_user_model_id = "Deezer.exe"
            session2.get_playback_info.return_value.playback_status = STATUS_PLAYING
            token2_p = MagicMock()
            token2_pb = MagicMock()
            session2.add_media_properties_changed.return_value = token2_p
            session2.add_playback_info_changed.return_value = token2_pb

            mock_mgr = MagicMock()
            mock_mgr.get_sessions.return_value = [session1, session2]
            listener.manager = mock_mgr

            # Initial scan: both sessions attached
            listener._scan_all_sessions()
            self.assertEqual(len(listener._attached_sessions), 2)
            self.assertEqual(session1.add_media_properties_changed.call_count, 1)
            self.assertEqual(session1.add_playback_info_changed.call_count, 1)
            self.assertEqual(session2.add_media_properties_changed.call_count, 1)
            self.assertEqual(session2.add_playback_info_changed.call_count, 1)

            # Subsequent scan with same sessions: MUST NOT re-attach or leak listeners
            listener._scan_all_sessions()
            self.assertEqual(session1.add_media_properties_changed.call_count, 1)
            self.assertEqual(session2.add_media_properties_changed.call_count, 1)
            self.assertEqual(len(listener._attached_sessions), 2)

            # Session2 terminates: must be pruned and event listeners removed
            mock_mgr.get_sessions.return_value = [session1]
            listener._scan_all_sessions()
            self.assertEqual(len(listener._attached_sessions), 1)
            self.assertIn(session1, listener._attached_sessions)
            self.assertNotIn(session2, listener._attached_sessions)
            session2.remove_media_properties_changed.assert_called_once_with(token2_p)
            session2.remove_playback_info_changed.assert_called_once_with(token2_pb)

            # Listener stop: cleans up all remaining sessions
            listener.stop()
            self.assertEqual(len(listener._attached_sessions), 0)
            session1.remove_media_properties_changed.assert_called_once_with(token1_p)
            session1.remove_playback_info_changed.assert_called_once_with(token1_pb)

    def test_media_listener_debounced_schedule_check(self):
        import tempfile
        from pathlib import Path
        from media_listener import MediaListener

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Config(custom_path=Path(tmpdir) / "cfg.json")
            listener = MediaListener(on_update=AsyncMock(), config=cfg)
            listener._running = True

            loop = asyncio.new_event_loop()
            listener._loop = loop
            check_mock = AsyncMock()
            listener.check_current_media = check_mock

            # Rapid triggers
            listener._schedule_check("props_changed")
            listener._schedule_check("props_changed")
            listener._schedule_check("playback_changed")

            # Run loop to process the debounced task
            loop.run_until_complete(asyncio.sleep(0.08))
            loop.close()

            # Debouncing should coalesce rapid bursts into a single execution
            self.assertEqual(check_mock.call_count, 1)
            self.assertEqual(check_mock.call_args[1].get("trigger"), "playback_changed")

    def test_sync_loop_task_is_kept_and_cancelled_on_stop(self):
        from media_listener import MediaListener

        async def run_test():
            listener = MediaListener(on_update=AsyncMock())
            with patch.object(listener, "_init_manager", AsyncMock()), \
                 patch.object(listener, "check_current_media", AsyncMock()):
                await listener.start()
                task = listener._sync_task
                self.assertIsNotNone(task)
                self.assertFalse(task.done())
                listener.stop()
                await asyncio.sleep(0)
                self.assertTrue(task.cancelled() or task.done())

        asyncio.run(run_test())

    def test_thumbnail_stream_disposal(self):
        from media_listener import MediaListener
        listener = MediaListener(on_update=AsyncMock())

        mock_stream = MagicMock()
        mock_stream.size = 100
        mock_thumb_ref = MagicMock()
        mock_thumb_ref.open_read_async = AsyncMock(return_value=mock_stream)

        with patch("media_listener.wss.DataReader") as mock_reader_cls:
            mock_reader = MagicMock()
            mock_reader.load_async = AsyncMock()
            mock_reader_cls.return_value = mock_reader

            # Test successful read closes both reader and stream
            res = asyncio.run(listener._read_thumbnail(mock_thumb_ref))
            self.assertIsNotNone(res)
            mock_reader.close.assert_called_once()
            mock_stream.close.assert_called_once()

        # Test error path also safely closes stream
        mock_stream.reset_mock()
        with patch("media_listener.wss.DataReader", side_effect=RuntimeError("COM error")):
            res = asyncio.run(listener._read_thumbnail(mock_thumb_ref))
            self.assertIsNone(res)
            mock_stream.close.assert_called_once()

    def test_webview_visibility_and_run_js(self):
        from ui_webview import WebviewDashboard
        from config import Config
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Config(custom_path=Path(tmpdir) / "cfg.json")
            dash = WebviewDashboard(cfg, MagicMock(), lambda: None)
            mock_window = MagicMock()
            dash.window = mock_window

            # Window hidden: should NOT push to webview
            dash.is_visible = False
            from media_listener import TrackInfo
            track = TrackInfo(is_playing=True, title="Test Song", artist="Artist", thumbnail_bytes=b"123")
            dash.update_media(track)
            mock_window.run_js.assert_not_called()
            mock_window.evaluate_js.assert_not_called()

            # Window visible: should call run_js
            dash.is_visible = True
            dash.update_media(track)
            mock_window.run_js.assert_called_once()
            mock_window.evaluate_js.assert_not_called()

    def test_tray_state_caching(self):
        from tray import TrayApp
        from config import Config
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Config(custom_path=Path(tmpdir) / "cfg.json")
            tray = TrayApp(cfg, lambda: None, lambda x: None, lambda: None)
            tray.icon = MagicMock()

            # First update sets state
            tray.update_state(is_playing=True, is_paused=False, track_summary="Song - Artist")
            first_key = tray._last_rendered_state
            self.assertIsNotNone(first_key)
            self.assertEqual(tray.icon.title, "Tuneshine: Song - Artist"[:64])

            # Duplicate call with identical parameters should skip redraw
            tray.icon.title = "Unchanged"
            tray.update_state(is_playing=True, is_paused=False, track_summary="Song - Artist")
            self.assertEqual(tray.icon.title, "Unchanged")


if __name__ == "__main__":
    unittest.main()




