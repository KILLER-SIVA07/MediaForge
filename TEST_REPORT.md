# MediaForge AI V3 — test report

The Windows integration suite passed all 14 tests in 25.01 seconds. Python and JavaScript syntax, interface IDs, and the control visibility for each presentation style and tool passed validation.

The suite exercises authentication, permission checks, upload and prompt validation, rejection of removed tools, PPTX/PDF rendering, speech synthesis, audio and video export, WebSocket updates, project management, and the response when CUDA video is disabled.

Automated storyboard and image tests use sample model outputs. They verify that the original workflows render their own scenes, preserve edited narration, and export an MP4 with an audio stream, synchronized audio, and subtitles. The tests also cover OpenVINO model selection on Windows CPU and artwork settings with guidance disabled.

A separate end-to-end test uploaded a synthetic two-slide water-cycle presentation and used local Ollama, eSpeak NG, and FFmpeg. It exported the default AI explainer as an MP4 and WAV, both 20.97 seconds, with an MP3, subtitle file, and topic-specific script. The updated homepage and health endpoint responded on port 8000.

A live illustrated export used Ollama and local OpenVINO artwork generation on a single-slide presentation. It produced an MP4 and WAV, both 11.46 seconds, with a separate MP3, script, and subtitles.

For the redesigned interface, all 14 integration tests passed again. Headless Edge verified desktop and mobile layouts, light and dark themes, account registration, presentation upload and narration editing, draft preservation when switching tools, audio generation and download, and project history. Desktop, mobile, sign-in, and project screens were also checked visually.

After separating the backend, frontend, and database folders, all 15 integration tests passed. SQLite passed its integrity check, and the database and saved exports matched their pre-move checksums. The live app served its frontend assets from the new folder and returned HTTP 404 for the SQLite file through the static route.

## Smart Animated Video

- All 35 Windows regression tests passed, including existing authentication, project storage, and generation modes. The Smart PPT integration test rendered an actual ten-slide deck through LibreOffice, offline speech, and FFmpeg, with mocked director responses and test-account email delivery.
- The deck covers text-only slides, stacks, networks, geometry, orbits, exact chart values, currency values in a table, an embedded image, a diagram, and English and Tamil content. The test checked all ten original slide numbers, timed narration and captions, visual template selection, video preview and download, and private project access.
- The tests exercised all twenty templates at landscape, square, and portrait sizes. They also checked cancellation during analysis, validation of corrupt model responses and unsafe presentation archives, and rejection of missing or truncated MP4 narration.
- Edge loaded the new workspace, accepted a real PPTX through the file input, and showed the relevant controls when switching between Smart Animated Video and Original slides. The online voice option was disabled under the default local settings.
- The optional Manim renderer produced the exact 54 requested frames for a two-segment Pythagoras demonstration. The Windows text shaper rendered Tamil with no missing glyphs in the Nirmala UI smoke test.
- The stack and Pythagoras samples used real local Qwen3-VL 4B inference on the CPU and offline speech. The stack uses the built-in vector templates, and the Pythagoras sample uses Manim. The director’s scene plans and narration were retained where supported. Verified narration supplies the stack pop state and the relationship between the three squares. FFprobe validated H.264 and AAC streams and matched their durations against the narration timeline. FFmpeg decoded each final MP4 successfully.
- The localhost homepage served the Smart PPT workspace, required authentication for its settings endpoint, and passed the SQLite integrity check against the existing application database.
