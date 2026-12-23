import java.awt.*;
import java.awt.datatransfer.DataFlavor;
import java.awt.datatransfer.StringSelection;
import java.awt.event.*;
import java.awt.geom.*;
import java.awt.image.BufferedImage;
import java.io.*;
import java.net.URI;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.*;
import java.util.List;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;
import java.util.regex.Pattern;
import javax.imageio.IIOImage;
import javax.imageio.ImageIO;
import javax.imageio.ImageWriteParam;
import javax.imageio.stream.ImageOutputStream;
import javax.sound.sampled.*;
import javax.swing.*;
import javax.swing.Timer;
import javax.swing.border.EmptyBorder;
import javax.swing.border.LineBorder;

public class JarvisBrain {
    static final boolean IS_WIN = System.getProperty("os.name", "").toLowerCase().contains("win");
    static final Path MEM_FILE = Path.of("jarvis_mem.json");
    static final Path SKILL_DIR = Path.of("jarvis_skills");
    static final Path WORK_DIR = Path.of("jarvis_workspace");
    static final int MAX_STEPS = 10;

    static final List<Pattern> RISKY = List.of(
        Pattern.compile("\\brm\\s", Pattern.CASE_INSENSITIVE),
        Pattern.compile("\\bdel\\s", Pattern.CASE_INSENSITIVE),
        Pattern.compile("\\brmdir\\b", Pattern.CASE_INSENSITIVE),
        Pattern.compile("\\bremove-item\\b", Pattern.CASE_INSENSITIVE),
        Pattern.compile("\\bclear-content\\b", Pattern.CASE_INSENSITIVE),
        Pattern.compile("\\bformat\\b", Pattern.CASE_INSENSITIVE),
        Pattern.compile("\\bshutdown\\b", Pattern.CASE_INSENSITIVE),
        Pattern.compile("\\brestart-computer\\b", Pattern.CASE_INSENSITIVE),
        Pattern.compile("reg\\s+delete", Pattern.CASE_INSENSITIVE),
        Pattern.compile("git\\s+push", Pattern.CASE_INSENSITIVE),
        Pattern.compile("\\bdiskpart\\b", Pattern.CASE_INSENSITIVE),
        Pattern.compile("taskkill\\s+/f", Pattern.CASE_INSENSITIVE),
        Pattern.compile("\\bstop-process\\b", Pattern.CASE_INSENSITIVE),
        Pattern.compile("set-executionpolicy", Pattern.CASE_INSENSITIVE),
        Pattern.compile("invoke-expression", Pattern.CASE_INSENSITIVE),
        Pattern.compile("\\biex\\b", Pattern.CASE_INSENSITIVE),
        Pattern.compile("curl.*\\|", Pattern.CASE_INSENSITIVE),
        Pattern.compile("wget.*\\|", Pattern.CASE_INSENSITIVE),
        Pattern.compile("\\bnetsh\\b", Pattern.CASE_INSENSITIVE),
        Pattern.compile("\\bbcdedit\\b", Pattern.CASE_INSENSITIVE)
    );
    static final Pattern BAD_OPEN = Pattern.compile("[&|;<>`$]");
    static final Pattern SKILL_NAME = Pattern.compile("^[a-zA-Z0-9_-]{2,32}$");
    static final DateTimeFormatter TIME_FMT = DateTimeFormatter.ofPattern("dd MMM HH:mm");

    static final BufferedReader IN = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
    static final Memory mem = new Memory();
    static final Llm llm = new Llm();
    static final VoiceRec mic = new VoiceRec();
    static final ScheduledExecutorService scheduler = Executors.newSingleThreadScheduledExecutor(r -> {
        Thread t = new Thread(r, "jarvis-scheduler");
        t.setDaemon(true);
        return t;
    });

    static final AtomicBoolean busy = new AtomicBoolean(false);
    static final AtomicBoolean cancelFlag = new AtomicBoolean(false);
    static final AtomicLong speakSeq = new AtomicLong(0);

    static volatile boolean cliMode = false;
    static volatile boolean voiceOn = true;
    static volatile boolean criticOn = true;
    static volatile boolean offlineOn = false;
    static volatile boolean speaking = false;
    static volatile String forceMode = "AUTO";
    static volatile String pendingImg = null;
    static volatile String lastGoal = "";
    static volatile Process speakProc = null;
    static volatile RingHud hud = null;

    enum State { IDLE, LISTENING, THINKING, ACTING, SPEAKING, ERROR }
    record Msg(String role, String text, String imgB64, String audioB64) {}

    public static void main(String[] args) throws Exception {
        Files.createDirectories(SKILL_DIR);
        Files.createDirectories(WORK_DIR);
        mem.load();

        for (String a : args) {
            if (a.equalsIgnoreCase("--cli")) cliMode = true;
        }
        if (GraphicsEnvironment.isHeadless()) cliMode = true;

        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            cancelFlag.set(true);
            mic.abort();
            stopSpeech();
            scheduler.shutdownNow();
            mem.save();
        }));

        startReminderLoop();

        if (!cliMode) {
            SwingUtilities.invokeAndWait(() -> {
                try {
                    hud = new RingHud();
                    hud.showRing();
                } catch (Exception e) {
                    System.out.println("[HUD ERROR] Falling back to CLI: " + e.getMessage());
                    cliMode = true;
                }
            });
        }

        if (!cliMode) {
            System.out.println("=== JARVIS BRAIN HUD STARTED (Java 21) ===");
            System.out.println("Style: " + llm.style + " | Ring: Click=Voice, DoubleClick=Command, RightClick=Menu");
            if (!offlineOn && llm.apiKey.isBlank() && llm.style.equals("gemini")) {
                showResult("JARVIS Setup Required", "GEMINI_API_KEY env var set nahi hai.\n\nPowerShell me set karein:\n$env:GEMINI_API_KEY=\"APNI_KEY\"\n$env:JARVIS_MODEL=\"APNA_ACTIVE_MODEL_ID\"");
            } else if (!offlineOn && llm.baseModel.isBlank()) {
                showResult("JARVIS Setup Required", "JARVIS_MODEL env var set nahi hai.\n\nPowerShell me set karein:\n$env:JARVIS_MODEL=\"APNA_ACTIVE_MODEL_ID\"");
            }
            new CountDownLatch(1).await();
        } else {
            runCli();
        }
    }

    static void runCli() throws Exception {
        System.out.println("=== JARVIS BRAIN CLI (Java 21) ===");
        System.out.println("Style: " + llm.style + " | OS: " + (IS_WIN ? "Windows" : "Other"));
        System.out.println("Commands: /god <task> | /fix <note> | /learn <fact> | /skills | /mem | /reminders");
        System.out.println("          /mode auto|fast|code|deep|vision|local | /voice on|off | /critic on|off | /offline on|off | /stop | /exit\n");
        if (!offlineOn && llm.apiKey.isBlank() && llm.style.equals("gemini")) {
            System.out.println("[WARN] GEMINI_API_KEY env var missing.");
        }
        if (!offlineOn && llm.baseModel.isBlank()) {
            System.out.println("[WARN] JARVIS_MODEL env var missing.");
        }
        while (true) {
            System.out.print("\nYou> ");
            String line = IN.readLine();
            if (line == null) break;
            line = line.trim();
            if (line.isEmpty()) continue;
            if (line.equalsIgnoreCase("/exit")) break;
            submitInput(line, false);
        }
        System.out.println("JARVIS stopped.");
    }

    static void submitInput(String line, boolean async) {
        String s = line.trim();
        if (s.isEmpty()) return;
        if (s.equalsIgnoreCase("/stop")) {
            cancelFlag.set(true);
            mic.abort();
            stopSpeech();
            notifyOut("Stopped", "Active task cancelled.");
            return;
        }
        if (handleCmd(s)) return;

        final boolean useCouncil = s.startsWith("/god ");
        final String goal = useCouncil ? s.substring(5).trim() : s;
        if (goal.isEmpty()) return;

        Runnable task = () -> {
            if (useCouncil) runCouncil(goal);
            else runAgent(goal, null);
        };
        if (async) Thread.ofVirtual().start(task);
        else task.run();
    }

    static boolean handleCmd(String line) {
        if (line.startsWith("/fix ")) {
            String note = line.substring(5).trim();
            if (!note.isEmpty()) {
                mem.addLesson("Fix for [" + (lastGoal.isEmpty() ? "general" : trim(lastGoal, 60)) + "]: " + note);
                notifyOut("Learned", "Fix memory me save ho gaya.");
            }
            return true;
        }
        if (line.startsWith("/learn ")) {
            String f = line.substring(7).trim();
            if (!f.isEmpty()) {
                mem.addFact(f);
                notifyOut("Saved", "Fact permanent memory me save ho gaya.");
            }
            return true;
        }
        if (line.equals("/skills")) {
            Map<String, String> sk = mem.skillsSnapshot();
            if (sk.isEmpty()) notifyOut("Skills", "Abhi koi custom skill saved nahi hai.");
            else {
                StringBuilder sb = new StringBuilder();
                sk.forEach((k, v) -> sb.append("- ").append(k).append(": ").append(v).append("\n"));
                notifyOut("Saved Skills", sb.toString().trim());
            }
            return true;
        }
        if (line.equals("/mem")) {
            notifyOut("JARVIS Memory", mem.summary());
            return true;
        }
        if (line.equals("/reminders")) {
            notifyOut("Reminders", mem.listReminders());
            return true;
        }
        if (line.startsWith("/voice ")) {
            voiceOn = line.endsWith("on");
            if (!voiceOn) stopSpeech();
            notifyOut("Voice", voiceOn ? "Voice ON" : "Voice OFF");
            return true;
        }
        if (line.startsWith("/critic ")) {
            criticOn = line.endsWith("on");
            notifyOut("Critic", criticOn ? "Critic ON" : "Critic OFF");
            return true;
        }
        if (line.startsWith("/offline ")) {
            offlineOn = line.endsWith("on");
            notifyOut("Offline", offlineOn ? "Offline local mode ON" : "Offline local mode OFF");
            return true;
        }
        if (line.startsWith("/mode ")) {
            String m = line.substring(6).trim().toUpperCase();
            if (List.of("AUTO", "FAST", "CODE", "DEEP", "VISION", "LOCAL").contains(m)) {
                forceMode = m;
                notifyOut("Mode", "Mode set: " + forceMode);
            } else {
                notifyOut("Mode", "Use: auto | fast | code | deep | vision | local");
            }
            return true;
        }
        return false;
    }

    static void startVoiceToggle() {
        if (mic.isRecording()) {
            setState(State.THINKING, "Processing voice...");
            Thread.ofVirtual().start(() -> {
                String audioB64 = mic.stopAndEncode();
                if (audioB64 == null) {
                    setState(State.IDLE, "");
                    return;
                }
                if (offlineOn || !llm.style.equals("gemini")) {
                    setState(State.ERROR, "Voice needs Gemini");
                    showResult("Voice Input", "Direct audio input Gemini API mode me chalta hai.\nAbhi double-click karke command type karo ya JARVIS_API_STYLE=gemini rakho.");
                    resetIdleLater();
                    return;
                }
                runAgent("Listen to the user's audio command carefully and execute it as JARVIS.", audioB64);
            });
            return;
        }
        if (busy.get()) {
            setState(State.ACTING, "Busy - wait");
            return;
        }
        stopSpeech();
        boolean started = mic.start(() -> {
            if (mic.isRecording()) startVoiceToggle();
        });
        if (started) {
            setState(State.LISTENING, "Listening... click to send");
        } else {
            setState(State.ERROR, "Mic unavailable");
            showResult("Microphone Error", "Mic access nahi mila. Double-click karke command type kar sakte ho.");
            resetIdleLater();
        }
    }

    // ---- God-Level Multi-Perspective Council Mode (/god) ----
    static void runCouncil(String goal) {
        if (!busy.compareAndSet(false, true)) {
            notifyOut("Busy", "Ek task pehle se chal raha hai.");
            return;
        }
        cancelFlag.set(false);
        lastGoal = goal;
        setState(State.THINKING, "Council thinking...");
        try {
            String memCtx = mem.recall(goal);
            String draftA;
            String draftB;
            try (var ex = Executors.newVirtualThreadPerTaskExecutor()) {
                Future<String> fa = ex.submit(() -> llm.callWithFallback(
                    offlineOn ? "LOCAL" : "DEEP",
                    "You are JARVIS Architect. Solve with first-principles logic, edge cases, security, and exact steps.\nMEMORY:\n" + memCtx,
                    List.of(new Msg("user", goal, null, null)),
                    false
                ));
                Future<String> fb = ex.submit(() -> llm.callWithFallback(
                    offlineOn ? "LOCAL" : "CODE",
                    "You are JARVIS Pragmatist. Give the cleanest, fastest, bug-free practical solution and catch hidden traps.\nMEMORY:\n" + memCtx,
                    List.of(new Msg("user", goal, null, null)),
                    false
                ));
                draftA = fa.get(70, TimeUnit.SECONDS);
                draftB = fb.get(70, TimeUnit.SECONDS);
            }
            if (cancelFlag.get()) return;
            String finalAns = llm.callWithFallback(
                offlineOn ? "LOCAL" : "DEEP",
                "You are JARVIS Synthesizer. Merge both drafts into ONE sharpest, bug-free, direct final answer in the user's language (Roman Hindi/Hinglish if user wrote that). Eliminate fluff and resolve contradictions.",
                List.of(new Msg("user", "GOAL:\n" + goal + "\n\nDRAFT A (Architect):\n" + draftA + "\n\nDRAFT B (Pragmatist):\n" + draftB, null, null)),
                false
            );
            if (criticOn && !cancelFlag.get()) {
                String verdict = runCritic(goal, "COUNCIL_SYNTHESIS", finalAns, "DEEP");
                if (!verdict.toUpperCase().startsWith("PASS")) {
                    finalAns = llm.callWithFallback(
                        offlineOn ? "LOCAL" : "DEEP",
                        "Fix every issue listed by Critic and return ONLY the improved final answer.",
                        List.of(new Msg("user", "GOAL:\n" + goal + "\n\nDRAFT:\n" + finalAns + "\n\nCRITIC:\n" + verdict, null, null)),
                        false
                    );
                }
            }
            deliverFinal("JARVIS Council", finalAns, trim(finalAns.replaceAll("\\s+", " "), 180));
        } catch (Exception e) {
            setState(State.ERROR, "Council error");
            notifyOut("Council Error", e.getMessage());
            resetIdleLater();
        } finally {
            busy.set(false);
            if (!speaking) setState(State.IDLE, "");
        }
    }

    // ---- Main Autonomous Assistant Loop ----
    static void runAgent(String goal, String audioB64) {
        if (!busy.compareAndSet(false, true)) {
            notifyOut("Busy", "Ek task pehle se chal raha hai.");
            return;
        }
        cancelFlag.set(false);
        pendingImg = null;
        lastGoal = goal;

        String mode = route(goal, audioB64 != null);
        List<Msg> history = new ArrayList<>();
        StringBuilder log = new StringBuilder();
        int toolRuns = 0;
        int criticFails = 0;
        int badJson = 0;
        boolean hadToolError = false;

        String initialPrompt = (audioB64 != null
            ? "USER SENT VOICE AUDIO. Understand Hindi/Hinglish/English intent, transcribe briefly into JSON field 'heard', then run the right tool action.\n"
            : "GOAL: " + goal + "\n")
            + "TIME: " + LocalDateTime.now().format(TIME_FMT)
            + " | OS: " + (IS_WIN ? "Windows" : System.getProperty("os.name"));
        history.add(new Msg("user", initialPrompt, null, audioB64));

        try {
            for (int step = 1; step <= MAX_STEPS; step++) {
                if (cancelFlag.get()) {
                    System.out.println("[CANCELLED]");
                    return;
                }
                if (pendingImg != null) {
                    mode = offlineOn ? "LOCAL" : "VISION";
                    Msg last = history.remove(history.size() - 1);
                    history.add(new Msg(last.role(), last.text(), pendingImg, null));
                    pendingImg = null;
                } else if (offlineOn) {
                    mode = "LOCAL";
                }

                setState(State.THINKING, "Step " + step + " (" + mode + ")");
                System.out.println("[" + step + "/" + MAX_STEPS + " | " + mode + "] thinking...");

                String raw;
                try {
                    raw = llm.callWithFallback(mode, buildSys(lastGoal), history, true);
                } catch (Exception e) {
                    setState(State.ERROR, "LLM error");
                    notifyOut("LLM Error", e.getMessage());
                    speak("Model call fail hua, setup check karo.");
                    resetIdleLater();
                    return;
                }

                // Clear heavy inline media from older turns after model saw it
                stripOldMedia(history);
                history.add(new Msg("assistant", raw, null, null));

                Map<String, Object> act = extractJson(raw);
                if (act == null || !act.containsKey("tool")) {
                    badJson++;
                    if (badJson >= 2) {
                        deliverFinal("JARVIS", raw, trim(raw, 160));
                        return;
                    }
                    history.add(new Msg("user", "FORMAT_ERROR: Reply ONLY with one valid JSON object matching the schema.", null, null));
                    continue;
                }

                String heard = asStr(act.get("heard"));
                if (!heard.isBlank() && audioB64 != null) {
                    lastGoal = heard;
                    history.set(0, new Msg("user", "GOAL (voice): " + heard, null, null));
                    System.out.println("  heard: " + heard);
                }

                String nextMode = asStr(act.get("mode")).toUpperCase();
                if (forceMode.equals("AUTO") && !offlineOn && List.of("FAST", "CODE", "DEEP", "VISION", "LOCAL").contains(nextMode)) {
                    mode = nextMode;
                }

                String thought = asStr(act.get("thought"));
                String tool = asStr(act.get("tool")).toLowerCase();
                String arg = asStr(act.get("arg"));
                String code = asStr(act.get("code"));
                String say = asStr(act.get("say"));

                if (!thought.isBlank()) System.out.println("  think: " + trim(thought, 220));

                if (tool.equals("finish")) {
                    String ans = !arg.isBlank() ? arg : say;
                    if (criticOn && criticFails < 2 && (toolRuns > 0 || mode.equals("CODE") || mode.equals("DEEP"))) {
                        setState(State.THINKING, "Verifying...");
                        System.out.println("  [critic] verifying...");
                        String verdict = runCritic(lastGoal, log.toString(), ans, mode);
                        if (!verdict.toUpperCase().startsWith("PASS")) {
                            criticFails++;
                            System.out.println("  [critic FAIL " + criticFails + "] " + verdict);
                            log.append("CRITIC_FAIL: ").append(verdict).append("\n");
                            history.add(new Msg("user", "CRITIC_REJECTED: " + verdict + "\nFix this thoroughly before calling finish.", null, null));
                            if (!offlineOn && !mode.equals("CODE")) mode = "DEEP";
                            trimHistory(history);
                            continue;
                        }
                        System.out.println("  [critic PASS]");
                    }
                    if (criticFails > 0 || hadToolError) {
                        mem.addLesson("For '" + trim(lastGoal, 60) + "', double-check tool outputs & verify before finishing.");
                    }
                    deliverFinal("JARVIS", ans, !say.isBlank() ? say : trim(ans, 160));
                    return;
                }

                setState(State.ACTING, tool);
                System.out.println("  tool: " + tool + (arg.isBlank() ? "" : " -> " + trim(arg, 120)));
                String out = runTool(tool, arg, code);
                toolRuns++;
                if (out.startsWith("ERROR:") || out.startsWith("TOOL_ERROR:") || out.startsWith("SKILL_SYNTAX_ERROR:") || out.contains("error:")) {
                    hadToolError = true;
                }
                log.append(tool).append("(").append(trim(arg, 80)).append(") => ").append(trim(out, 450)).append("\n");
                System.out.println("  obs: " + trim(out.replace("\n", " | "), 240));

                history.add(new Msg("user", "TOOL_RESULT (" + tool + "):\n" + out + "\nProceed with the next JSON action.", null, null));
                trimHistory(history);
            }

            deliverFinal("JARVIS", "Max steps reached. Console logs me last actions saved hain.", "Max steps ho gaye, log check karo.");
        } finally {
            busy.set(false);
            cancelFlag.set(false);
            if (!speaking) setState(State.IDLE, "");
        }
    }

    static void deliverFinal(String title, String text, String spoken) {
        System.out.println("\nJARVIS> " + text);
        if (!cliMode) {
            if (text.length() > 120 || text.contains("\n")) showResult(title, text);
            else if (hud != null) hud.setTempHint(trim(text, 64));
        }
        speak(spoken);
    }

    static String route(String goal, boolean isAudio) {
        if (offlineOn) return "LOCAL";
        if (!forceMode.equals("AUTO")) return forceMode;
        if (isAudio) return "FAST";
        String s = goal.toLowerCase();
        if (hasAny(s, "screen", "screenshot", "dikha", "dekh", "image", "photo", "ui")) return "VISION";
        if (hasAny(s, "java", "spring", "sql", "code", "bug", "error", "dsa", "compile", "script", "api")) return "CODE";
        if (hasAny(s, "plan", "design", "architecture", "why", "compare", "debug", "build", "analyze", "fix", "god")) return "DEEP";
        return "FAST";
    }

    static String buildSys(String goal) {
        return """
            You are JARVIS, a real Windows desktop AI assistant (not a chatbot).
            Reply with ONLY ONE valid JSON object per turn. No markdown fences, no extra prose.
            Schema:
            {"thought":"brief plan","heard":"optional voice transcript","mode":"FAST|CODE|DEEP|VISION|LOCAL","tool":"<name>","arg":"<string>","code":"<optional multiline text/code/script>","say":"<short 1-line Hinglish voice summary>"}

            Tools:
            - open: arg = app alias (intellij, chrome, notepad, explorer, cmd, powershell, calc), https URL, or local file path.
            - shell: arg = Windows PowerShell command (risky commands trigger user confirm).
            - screen: captures current laptop screen and attaches it as an image next turn.
            - window: returns active foreground window title.
            - clip: reads clipboard text.
            - set_clip: arg = text to copy into clipboard.
            - ui_action: desktop input (ALWAYS confirms with user).
                * arg = "paste", code = text to paste at cursor.
                * arg = "hotkey|ctrl+s" (supports ctrl, alt, shift, win, enter, esc, tab, space, f1-f12, a-z, 0-9).
                * arg = "click|x,y" (screen pixel coords).
            - list_dir: arg = folder path (defaults to current folder).
            - read_file: arg = file path (max 12k chars).
            - write_file: arg = file path, code = content (outside jarvis_workspace or overwrite asks confirm).
            - verify_java: compiles Java code with javac to catch real errors! arg = file.java (inside jarvis_workspace if code given), code = optional Java source.
            - web_fetch: arg = http/https URL (returns stripped page text, max 8k chars).
            - learn: arg = durable user fact, preference, or correction to remember permanently.
            - remind: arg = "minutes|message" to schedule persistent voice+popup reminder, or "list" to view upcoming.
            - skill_add: creates reusable PowerShell skill (auto syntax-checked first, then user confirm). arg = "skill_name|short description", code = .ps1 script starting with param($arg = '').
            - skill_run: runs saved skill. arg = "skill_name" or "skill_name|single_arg".
            - council: runs dual-perspective deep analysis on arg = tough problem statement.
            - finish: arg = final concise answer (put code/details here), say = short 1-line spoken Hinglish confirmation.

            Rules:
            - Prefer acting & verifying over guessing. Use verify_java when writing non-trivial Java code.
            - Match the user's language (Roman Hindi / Hinglish / English). Keep 'say' crisp and conversational.
            - If user teaches or corrects you, call learn immediately.

            MEMORY & SKILLS:
            """ + mem.recall(goal);
    }

    static String runCritic(String goal, String log, String finalAns, String mode) {
        String sys = "Strict verifier. Check if GOAL is genuinely solved using ONLY ACTION LOG and PROPOSED ANSWER. "
                   + "Reply EXACTLY 'PASS' if accurate and complete, else 'FAIL: <concrete issue>'.";
        String prompt = "GOAL:\n" + goal + "\n\nACTION LOG:\n" + log + "\n\nPROPOSED ANSWER:\n" + finalAns;
        String cm = offlineOn ? "LOCAL" : (mode.equals("CODE") ? "CODE" : "DEEP");
        try {
            String r = llm.callWithFallback(cm, sys, List.of(new Msg("user", prompt, null, null)), false);
            return (r == null || r.isBlank()) ? "PASS" : r.trim();
        } catch (Exception e) {
            System.out.println("  [critic skipped: " + e.getMessage() + "]");
            return "PASS";
        }
    }

    static String runTool(String tool, String arg, String code) {
        try {
            return switch (tool) {
                case "open" -> openApp(arg);
                case "shell" -> runPs(arg, true);
                case "screen" -> captureScreen();
                case "window" -> activeWindow();
                case "clip" -> readClip();
                case "set_clip" -> setClip(arg.isBlank() ? code : arg);
                case "ui_action" -> uiAction(arg, code);
                case "list_dir" -> listDir(arg);
                case "read_file" -> readFile(arg);
                case "write_file" -> writeFile(arg, code);
                case "verify_java" -> verifyJava(arg, code);
                case "web_fetch" -> webFetch(arg);
                case "learn" -> {
                    mem.addFact(arg);
                    yield "SAVED_TO_MEMORY: " + arg;
                }
                case "remind" -> addOrListReminder(arg);
                case "skill_add" -> skillAdd(arg, code);
                case "skill_run" -> skillRun(arg);
                case "council" -> quickCouncilTool(arg);
                default -> "UNKNOWN_TOOL: " + tool;
            };
        } catch (Exception e) {
            return "TOOL_ERROR: " + e.getMessage();
        }
    }

    static String quickCouncilTool(String question) throws Exception {
        if (question.isBlank()) return "ERROR: empty question for council";
        try (var ex = Executors.newVirtualThreadPerTaskExecutor()) {
            Future<String> a = ex.submit(() -> llm.callWithFallback(
                offlineOn ? "LOCAL" : "DEEP",
                "Analyze rigorously: assumptions, edge cases, exact plan.",
                List.of(new Msg("user", question, null, null)), false));
            Future<String> b = ex.submit(() -> llm.callWithFallback(
                offlineOn ? "LOCAL" : "CODE",
                "Give practical minimal bug-free implementation and spot pitfalls.",
                List.of(new Msg("user", question, null, null)), false));
            return "PERSPECTIVE_A:\n" + trim(a.get(60, TimeUnit.SECONDS), 2500)
                 + "\n\nPERSPECTIVE_B:\n" + trim(b.get(60, TimeUnit.SECONDS), 2500);
        }
    }

    static String openApp(String raw) throws Exception {
        String target = raw.trim();
        if (target.isEmpty()) return "ERROR: empty target";
        if (BAD_OPEN.matcher(target).find()) return "BLOCKED: unsafe characters in target";
        if ((target.startsWith("http://") || target.startsWith("https://")) && Desktop.isDesktopSupported()) {
            Desktop.getDesktop().browse(URI.create(target));
            return "OPENED_URL: " + target;
        }
        Path p = Path.of(target);
        if (Files.exists(p) && Desktop.isDesktopSupported()) {
            Desktop.getDesktop().open(p.toFile());
            return "OPENED_PATH: " + p.toAbsolutePath();
        }
        if (!IS_WIN) return "ERROR: app launching configured for Windows.";
        String cmd = switch (target.toLowerCase()) {
            case "intellij" -> "idea64.exe";
            case "chrome" -> "chrome.exe";
            case "notepad" -> "notepad.exe";
            case "explorer" -> "explorer.exe";
            case "cmd" -> "cmd.exe";
            case "powershell" -> "powershell.exe";
            case "calc" -> "calc.exe";
            default -> target;
        };
        new ProcessBuilder("cmd", "/c", "start", "", cmd).start();
        return "LAUNCHED: " + cmd;
    }

    static String runPs(String script, boolean checkRisk) {
        if (!IS_WIN) return "ERROR: shell tool uses Windows PowerShell.";
        if (script == null || script.isBlank()) return "ERROR: empty command";
        if (checkRisk && isRisky(script) && !confirm("RISKY COMMAND:\n" + script + "\n\nAllow execution?")) {
            return "CANCELLED_BY_USER";
        }
        try {
            return execProcess(new ProcessBuilder("powershell", "-NoProfile", "-Command", script), 25);
        } catch (Exception e) {
            return "SHELL_ERROR: " + e.getMessage();
        }
    }

    static String execProcess(ProcessBuilder pb, int timeoutSec) throws Exception {
        pb.redirectErrorStream(true);
        Process p = pb.start();
        StringBuilder out = new StringBuilder();
        Thread reader = Thread.ofVirtual().start(() -> {
            try (BufferedReader br = new BufferedReader(new InputStreamReader(p.getInputStream(), StandardCharsets.UTF_8))) {
                char[] buf = new char[1024];
                int n;
                while ((n = br.read(buf)) != -1) {
                    synchronized (out) {
                        if (out.length() < 6000) out.append(buf, 0, Math.min(n, 6000 - out.length()));
                    }
                }
            } catch (IOException ignored) {}
        });
        boolean ok = p.waitFor(timeoutSec, TimeUnit.SECONDS);
        if (!ok) {
            p.destroyForcibly();
            reader.join(1000);
            synchronized (out) { return "TIMEOUT (" + timeoutSec + "s). Partial:\n" + out.toString().trim(); }
        }
        reader.join(1500);
        String text;
        synchronized (out) { text = out.toString().trim(); }
        return text.isEmpty() ? "DONE (exit " + p.exitValue() + ")" : text;
    }

    static String captureScreen() {
        try {
            if (GraphicsEnvironment.isHeadless()) return "ERROR: headless environment";
            Dimension d = Toolkit.getDefaultToolkit().getScreenSize();
            BufferedImage raw = new Robot().createScreenCapture(new Rectangle(d));
            int tw = Math.min(1280, raw.getWidth());
            int th = (int) Math.round(raw.getHeight() * (tw / (double) raw.getWidth()));
            BufferedImage rgb = new BufferedImage(tw, th, BufferedImage.TYPE_INT_RGB);
            Graphics2D g = rgb.createGraphics();
            g.setRenderingHint(RenderingHints.KEY_INTERPOLATION, RenderingHints.VALUE_INTERPOLATION_BILINEAR);
            g.drawImage(raw, 0, 0, tw, th, null);
            g.dispose();

            ByteArrayOutputStream baos = new ByteArrayOutputStream();
            var writers = ImageIO.getImageWritersByFormatName("jpg");
            if (!writers.hasNext()) {
                ImageIO.write(rgb, "jpg", baos);
            } else {
                var w = writers.next();
                ImageWriteParam wp = w.getDefaultWriteParam();
                wp.setCompressionMode(ImageWriteParam.MODE_EXPLICIT);
                wp.setCompressionQuality(0.72f);
                try (ImageOutputStream ios = ImageIO.createImageOutputStream(baos)) {
                    w.setOutput(ios);
                    w.write(null, new IIOImage(rgb, null, null), wp);
                } finally {
                    w.dispose();
                }
            }
            pendingImg = Base64.getEncoder().encodeToString(baos.toByteArray());
            return "SCREEN_CAPTURED (" + tw + "x" + th + "). Image attached next turn.";
        } catch (Exception e) {
            return "SCREEN_ERROR: " + e.getMessage();
        }
    }

    static String activeWindow() {
        if (!IS_WIN) return "ERROR: activeWindow only on Windows.";
        String ps = """
            Add-Type @'
            using System;
            using System.Runtime.InteropServices;
            using System.Text;
            public class JarvisWin {
              [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
              [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder s, int c);
            }
            '@
            $sb = New-Object System.Text.StringBuilder 256
            [void][JarvisWin]::GetWindowText([JarvisWin]::GetForegroundWindow(), $sb, 256)
            $sb.ToString()
            """;
        return runPs(ps, false);
    }

    static String readClip() throws Exception {
        if (GraphicsEnvironment.isHeadless()) return "ERROR: headless environment";
        var cb = Toolkit.getDefaultToolkit().getSystemClipboard();
        return cb.isDataFlavorAvailable(DataFlavor.stringFlavor)
            ? trim((String) cb.getData(DataFlavor.stringFlavor), 5000)
            : "(clipboard empty or non-text)";
    }

    static String setClip(String text) {
        if (GraphicsEnvironment.isHeadless()) return "ERROR: headless environment";
        Toolkit.getDefaultToolkit().getSystemClipboard().setContents(new StringSelection(text), null);
        return "CLIPBOARD_UPDATED (" + text.length() + " chars)";
    }

    static String uiAction(String arg, String code) throws Exception {
        if (GraphicsEnvironment.isHeadless()) return "ERROR: headless environment";
        String[] parts = arg.split("\\|", 2);
        String kind = parts[0].trim().toLowerCase();
        String val = parts.length > 1 ? parts[1].trim() : "";

        if (!confirm("DESKTOP UI ACTION:\nType: " + kind + "\nTarget: " + (kind.equals("paste") ? trim(code, 120) : val) + "\nAllow?")) {
            return "CANCELLED_BY_USER";
        }
        Robot bot = new Robot();
        bot.setAutoDelay(35);
        return switch (kind) {
            case "paste" -> {
                setClip(code);
                Thread.sleep(120);
                bot.keyPress(KeyEvent.VK_CONTROL);
                bot.keyPress(KeyEvent.VK_V);
                bot.keyRelease(KeyEvent.VK_V);
                bot.keyRelease(KeyEvent.VK_CONTROL);
                yield "PASTED (" + code.length() + " chars)";
            }
            case "click" -> {
                String[] xy = val.split(",");
                if (xy.length != 2) yield "ERROR: use click|x,y";
                int x = Integer.parseInt(xy[0].trim());
                int y = Integer.parseInt(xy[1].trim());
                bot.mouseMove(x, y);
                Thread.sleep(50);
                bot.mousePress(InputEvent.BUTTON1_DOWN_MASK);
                bot.mouseRelease(InputEvent.BUTTON1_DOWN_MASK);
                yield "CLICKED (" + x + "," + y + ")";
            }
            case "hotkey" -> sendHotkey(bot, val);
            default -> "ERROR: unknown ui_action (use paste | click|x,y | hotkey|ctrl+s)";
        };
    }

    static String sendHotkey(Robot bot, String combo) {
        if (combo.isBlank()) return "ERROR: empty hotkey";
        String[] tokens = combo.toLowerCase().split("\\+");
        List<Integer> codes = new ArrayList<>();
        for (String raw : tokens) {
            String t = raw.trim();
            int kc = switch (t) {
                case "ctrl", "control" -> KeyEvent.VK_CONTROL;
                case "alt" -> KeyEvent.VK_ALT;
                case "shift" -> KeyEvent.VK_SHIFT;
                case "win", "meta" -> KeyEvent.VK_WINDOWS;
                case "enter", "return" -> KeyEvent.VK_ENTER;
                case "esc", "escape" -> KeyEvent.VK_ESCAPE;
                case "tab" -> KeyEvent.VK_TAB;
                case "space" -> KeyEvent.VK_SPACE;
                case "backspace" -> KeyEvent.VK_BACK_SPACE;
                case "delete", "del" -> KeyEvent.VK_DELETE;
                case "up" -> KeyEvent.VK_UP;
                case "down" -> KeyEvent.VK_DOWN;
                case "left" -> KeyEvent.VK_LEFT;
                case "right" -> KeyEvent.VK_RIGHT;
                case "home" -> KeyEvent.VK_HOME;
                case "end" -> KeyEvent.VK_END;
                case "f1" -> KeyEvent.VK_F1; case "f2" -> KeyEvent.VK_F2; case "f3" -> KeyEvent.VK_F3;
                case "f4" -> KeyEvent.VK_F4; case "f5" -> KeyEvent.VK_F5; case "f6" -> KeyEvent.VK_F6;
                case "f7" -> KeyEvent.VK_F7; case "f8" -> KeyEvent.VK_F8; case "f9" -> KeyEvent.VK_F9;
                case "f10" -> KeyEvent.VK_F10; case "f11" -> KeyEvent.VK_F11; case "f12" -> KeyEvent.VK_F12;
                default -> (t.length() == 1) ? KeyEvent.getExtendedKeyCodeForChar(t.charAt(0)) : KeyEvent.VK_UNDEFINED;
            };
            if (kc == KeyEvent.VK_UNDEFINED) return "ERROR: unknown key '" + t + "'";
            codes.add(kc);
        }
        int pressed = 0;
        try {
            for (int c : codes) { bot.keyPress(c); pressed++; }
        } finally {
            for (int i = pressed - 1; i >= 0; i--) bot.keyRelease(codes.get(i));
        }
        return "HOTKEY_SENT: " + combo;
    }

    static String listDir(String arg) throws Exception {
        Path dir = (arg == null || arg.isBlank()) ? Path.of(".") : Path.of(arg.trim());
        if (!Files.isDirectory(dir)) return "ERROR: not a directory -> " + dir;
        StringBuilder sb = new StringBuilder();
        try (var stream = Files.list(dir)) {
            List<Path> items = stream.limit(80).toList();
            for (Path p : items) {
                if (Files.isDirectory(p)) sb.append("[DIR]  ").append(p.getFileName()).append("\n");
                else sb.append("[FILE] ").append(p.getFileName()).append(" (").append(Files.size(p)).append(" B)\n");
            }
        }
        return sb.isEmpty() ? "(empty directory)" : sb.toString().trim();
    }

    static String readFile(String path) throws Exception {
        if (path == null || path.isBlank()) return "ERROR: empty path";
        Path p = Path.of(path.trim());
        if (!Files.exists(p)) return "ERROR: file not found -> " + p;
        return trim(Files.readString(p, StandardCharsets.UTF_8), 12000);
    }

    static String writeFile(String path, String code) throws Exception {
        if (path == null || path.isBlank()) return "ERROR: empty path";
        Path p = Path.of(path.trim()).toAbsolutePath().normalize();
        Path safe = WORK_DIR.toAbsolutePath().normalize();
        boolean needAsk = !p.startsWith(safe) || Files.exists(p);
        if (needAsk && !confirm("WRITE FILE:\n" + p + "\n(" + code.length() + " chars)\nAllow?")) {
            return "CANCELLED_BY_USER";
        }
        if (p.getParent() != null) Files.createDirectories(p.getParent());
        Files.writeString(p, code, StandardCharsets.UTF_8);
        return "WROTE_FILE: " + p + " (" + code.length() + " chars)";
    }

    static String verifyJava(String arg, String code) throws Exception {
        Path src;
        if (code != null && !code.isBlank()) {
            String rawName = arg.isBlank() ? "JarvisCheck.java" : arg.trim();
            String fn = Path.of(rawName).getFileName().toString();
            if (!fn.endsWith(".java")) fn += ".java";
            src = WORK_DIR.resolve(fn);
            Files.writeString(src, code, StandardCharsets.UTF_8);
        } else {
            if (arg == null || arg.isBlank()) return "ERROR: give Java file path or code.";
            src = Path.of(arg.trim());
            if (!Files.exists(src)) return "ERROR: file not found -> " + src;
        }
        Path tmpOut = Files.createTempDirectory("jarvis_javac_");
        try {
            String res = execProcess(new ProcessBuilder("javac", "-d", tmpOut.toString(), src.toAbsolutePath().toString()), 25);
            if (res.startsWith("DONE (exit 0)")) return "COMPILE_OK: " + src.toAbsolutePath();
            return "JAVAC_OUTPUT:\n" + res;
        } finally {
            try (var walk = Files.walk(tmpOut)) {
                walk.sorted(Comparator.reverseOrder()).forEach(p -> {
                    try { Files.deleteIfExists(p); } catch (IOException ignored) {}
                });
            } catch (IOException ignored) {}
        }
    }

    static String webFetch(String url) throws Exception {
        String u = url.trim();
        if (!u.startsWith("http://") && !u.startsWith("https://")) return "ERROR: only http/https URLs allowed";
        URI uri = URI.create(u);
        if (uri.getHost() == null) return "ERROR: invalid URL host";
        HttpRequest req = HttpRequest.newBuilder(uri)
            .timeout(Duration.ofSeconds(15))
            .header("User-Agent", "JARVISAssistant/2.0")
            .GET()
            .build();
        HttpResponse<InputStream> resp = llm.client.send(req, HttpResponse.BodyHandlers.ofInputStream());
        if (resp.statusCode() >= 400) return "ERROR: HTTP " + resp.statusCode();
        ByteArrayOutputStream baos = new ByteArrayOutputStream();
        try (InputStream is = resp.body()) {
            byte[] buf = new byte[4096];
            int n, total = 0;
            while ((n = is.read(buf)) != -1 && total < 200_000) {
                int take = Math.min(n, 200_000 - total);
                baos.write(buf, 0, take);
                total += take;
            }
        }
        String html = baos.toString(StandardCharsets.UTF_8);
        String text = html
            .replaceAll("(?is)<script[^>]*>.*?</script>", " ")
            .replaceAll("(?is)<style[^>]*>.*?</style>", " ")
            .replaceAll("(?s)<[^>]+>", " ")
            .replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<")
            .replace("&gt;", ">").replace("&quot;", "\"").replace("&#39;", "'")
            .replaceAll("\\s+", " ").trim();
        return trim(text, 8000);
    }

    static String addOrListReminder(String arg) {
        if (arg == null || arg.isBlank() || arg.trim().equalsIgnoreCase("list")) {
            return mem.listReminders();
        }
        String[] p = arg.split("\\|", 2);
        if (p.length < 2) return "ERROR: use format minutes|message";
        double mins = Double.parseDouble(p[0].trim());
        if (!Double.isFinite(mins) || mins <= 0 || mins > 10080) return "ERROR: minutes must be between 0.1 and 10080";
        String msg = p[1].trim();
        if (msg.isEmpty()) return "ERROR: empty reminder message";
        long at = System.currentTimeMillis() + Math.round(mins * 60_000.0);
        mem.addReminder(at, msg);
        String when = LocalDateTime.ofInstant(Instant.ofEpochMilli(at), ZoneId.systemDefault()).format(TIME_FMT);
        return "REMINDER_SET: '" + msg + "' at " + when;
    }

    static String skillAdd(String arg, String code) throws Exception {
        if (code == null || code.isBlank()) return "ERROR: code field empty for skill_add";
        String[] parts = arg.split("\\|", 2);
        String name = parts[0].trim();
        String desc = parts.length > 1 ? parts[1].trim() : "Custom PowerShell skill";
        if (!SKILL_NAME.matcher(name).matches()) return "ERROR: invalid skill name (2-32 chars: letters/digits/_/-)";

        if (IS_WIN) {
            ProcessBuilder pb = new ProcessBuilder(
                "powershell", "-NoProfile", "-Command",
                "$e=$null; $null=[System.Management.Automation.Language.Parser]::ParseInput($env:JARVIS_CODE,[ref]$null,[ref]$e); " +
                "if($e -and $e.Count -gt 0){($e | ForEach-Object{$_.Message}) -join '; '}else{'OK'}"
            );
            pb.environment().put("JARVIS_CODE", code);
            String check = execProcess(pb, 10);
            if (!check.equalsIgnoreCase("OK")) {
                return "SKILL_SYNTAX_ERROR: " + check + " (Fix script and retry skill_add)";
            }
        }

        if (!confirm("SELF-UPGRADE SKILL: " + name + " (" + desc + ")\n--- SCRIPT (Syntax OK) ---\n" + trim(code, 1800) + "\nSave skill?")) {
            return "CANCELLED_BY_USER";
        }
        Files.writeString(SKILL_DIR.resolve(name + ".ps1"), code, StandardCharsets.UTF_8);
        mem.putSkill(name, desc);
        return "SKILL_SAVED: " + name;
    }

    static String skillRun(String arg) throws Exception {
        if (!IS_WIN) return "ERROR: skills run on Windows PowerShell.";
        String[] parts = arg.split("\\|", 2);
        String name = parts[0].trim();
        String param = parts.length > 1 ? parts[1].trim() : "";
        if (!SKILL_NAME.matcher(name).matches()) return "ERROR: invalid skill name";
        Path file = SKILL_DIR.resolve(name + ".ps1");
        if (!Files.exists(file)) return "ERROR: skill not found -> " + name;
        if (!param.isBlank() && isRisky(param) && !confirm("Skill arg looks risky: " + param + ". Run?")) {
            return "CANCELLED_BY_USER";
        }
        List<String> cmd = new ArrayList<>(List.of("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", file.toAbsolutePath().toString()));
        if (!param.isBlank()) cmd.add(param);
        return execProcess(new ProcessBuilder(cmd), 30);
    }

    static void startReminderLoop() {
        scheduler.scheduleAtFixedRate(() -> {
            try {
                List<String> due = mem.popDueReminders(System.currentTimeMillis());
                for (String m : due) {
                    System.out.println("\n[REMINDER] " + m);
                    if (!cliMode) showResult("JARVIS Reminder", m);
                    speak("Reminder: " + m);
                }
            } catch (Exception ignored) {}
        }, 5, 5, TimeUnit.SECONDS);
    }

    static void stopSpeech() {
        speakSeq.incrementAndGet();
        speaking = false;
        Process p = speakProc;
        if (p != null && p.isAlive()) p.destroyForcibly();
    }

    static void speak(String text) {
        if (!voiceOn || !IS_WIN || text == null || text.isBlank()) return;
        stopSpeech();
        long seq = speakSeq.incrementAndGet();
        speaking = true;
        setState(State.SPEAKING, "");
        String clean = trim(text.replaceAll("\\s+", " "), 320);
        Thread.ofVirtual().start(() -> {
            try {
                ProcessBuilder pb = new ProcessBuilder(
                    "powershell", "-NoProfile", "-Command",
                    "Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak($env:JARVIS_SAY)"
                );
                pb.environment().put("JARVIS_SAY", clean);
                Process p = pb.start();
                speakProc = p;
                p.waitFor(25, TimeUnit.SECONDS);
            } catch (Exception ignored) {
            } finally {
                if (speakSeq.get() == seq) {
                    speaking = false;
                    if (!busy.get() && !mic.isRecording()) setState(State.IDLE, "");
                }
            }
        });
    }

    static boolean confirm(String msg) {
        if (cliMode) {
            System.out.print("\n[CONFIRM] " + msg + " [y/N]: ");
            try {
                String ans = IN.readLine();
                return ans != null && ans.trim().equalsIgnoreCase("y");
            } catch (IOException e) {
                return false;
            }
        }
        final boolean[] res = {false};
        Runnable dlg = () -> {
            JTextArea area = new JTextArea(msg);
            area.setEditable(false);
            area.setLineWrap(true);
            area.setWrapStyleWord(true);
            area.setFont(new Font("Consolas", Font.PLAIN, 12));
            JScrollPane sp = new JScrollPane(area);
            sp.setPreferredSize(new Dimension(460, Math.min(260, Math.max(90, msg.split("\n").length * 20 + 30))));
            JDialog host = new JDialog((Frame) null, "JARVIS Confirmation", true);
            host.setAlwaysOnTop(true);
            host.setLocationRelativeTo(null);
            int choice = JOptionPane.showConfirmDialog(host, sp, "JARVIS Security Gate", JOptionPane.YES_NO_OPTION, JOptionPane.WARNING_MESSAGE);
            host.dispose();
            res[0] = (choice == JOptionPane.YES_OPTION);
        };
        try {
            if (SwingUtilities.isEventDispatchThread()) dlg.run();
            else SwingUtilities.invokeAndWait(dlg);
        } catch (Exception e) {
            return false;
        }
        return res[0];
    }

    static void notifyOut(String title, String msg) {
        System.out.println("[" + title + "] " + msg);
        if (!cliMode) showResult(title, msg);
    }

    static void showResult(String title, String text) {
        if (hud != null) hud.showResultCard(title, text);
    }

    static void setState(State s, String hint) {
        if (hud != null) hud.setState(s, hint);
    }

    static void resetIdleLater() {
        scheduler.schedule(() -> {
            if (!busy.get() && !mic.isRecording() && !speaking) setState(State.IDLE, "");
        }, 2500, TimeUnit.MILLISECONDS);
    }

    static boolean isRisky(String cmd) {
        return RISKY.stream().anyMatch(p -> p.matcher(cmd).find());
    }

    static boolean hasAny(String s, String... words) {
        for (String w : words) if (s.contains(w)) return true;
        return false;
    }

    static void stripOldMedia(List<Msg> h) {
        for (int i = 0; i < h.size(); i++) {
            Msg m = h.get(i);
            if (m.imgB64() != null) h.set(i, new Msg(m.role(), m.text() + "\n[screenshot inspected]", null, null));
            else if (m.audioB64() != null) h.set(i, new Msg(m.role(), m.text(), null, null));
        }
    }

    static void trimHistory(List<Msg> h) {
        while (h.size() > 16) {
            h.remove(1);
            h.remove(1);
        }
    }

    static String asStr(Object o) {
        return o == null ? "" : String.valueOf(o).trim();
    }

    static String trim(String s, int max) {
        if (s == null) return "";
        return s.length() <= max ? s : s.substring(0, max) + "...";
    }

    // ---- Lightweight Voice Recorder (16kHz Mono PCM -> WAV Base64) ----
    static class VoiceRec {
        final AtomicBoolean active = new AtomicBoolean(false);
        TargetDataLine line;
        ByteArrayOutputStream pcm;
        Thread worker;
        final AudioFormat fmt = new AudioFormat(16000f, 16, 1, true, false);

        boolean isRecording() { return active.get(); }

        synchronized boolean start(Runnable onMaxDuration) {
            if (active.get()) return true;
            try {
                DataLine.Info info = new DataLine.Info(TargetDataLine.class, fmt);
                if (!AudioSystem.isLineSupported(info)) return false;
                line = (TargetDataLine) AudioSystem.getLine(info);
                line.open(fmt);
                line.start();
                pcm = new ByteArrayOutputStream();
                active.set(true);
                worker = Thread.ofVirtual().start(() -> {
                    byte[] buf = new byte[4096];
                    long maxBytes = 16000L * 2 * 30; // 30 sec cap
                    while (active.get()) {
                        int n = line.read(buf, 0, buf.length);
                        if (n > 0) {
                            synchronized (this) {
                                if (pcm != null) pcm.write(buf, 0, n);
                                if (pcm != null && pcm.size() >= maxBytes) {
                                    SwingUtilities.invokeLater(onMaxDuration);
                                    break;
                                }
                            }
                        }
                    }
                });
                return true;
            } catch (Exception e) {
                abort();
                return false;
            }
        }

        synchronized String stopAndEncode() {
            if (!active.getAndSet(false)) return null;
            try {
                if (line != null) { line.stop(); line.close(); }
                if (worker != null) worker.join(1200);
                byte[] raw = pcm == null ? new byte[0] : pcm.toByteArray();
                pcm = null;
                if (raw.length < 9600) return null; // < 0.3s click ignored
                try (AudioInputStream ais = new AudioInputStream(new ByteArrayInputStream(raw), fmt, raw.length / fmt.getFrameSize());
                     ByteArrayOutputStream wav = new ByteArrayOutputStream()) {
                    AudioSystem.write(ais, AudioFileFormat.Type.WAVE, wav);
                    return Base64.getEncoder().encodeToString(wav.toByteArray());
                }
            } catch (Exception e) {
                return null;
            }
        }

        synchronized void abort() {
            active.set(false);
            try {
                if (line != null) { line.stop(); line.close(); }
            } catch (Exception ignored) {}
            pcm = null;
        }
    }

    // ---- Ultra-Clean Glowing Blue Particle-Ring HUD (Zero-Dep Swing/Java2D) ----
    static class RingHud {
        final JWindow win;
        final JPanel canvas;
        final JDialog cmdBar;
        final JTextField cmdField;
        final JDialog resCard;
        final JLabel resTitle;
        final JTextArea resArea;
        final Timer animTimer;
        final Timer clickTimer;

        volatile State state = State.IDLE;
        volatile String hint = "";
        volatile String tempHint = "";
        volatile long tempHintUntil = 0;
        double phase = 0;
        Point dragStartScreen;
        Point dragWinStart;
        boolean dragged = false;

        RingHud() {
            win = new JWindow();
            win.setSize(124, 124);
            win.setAlwaysOnTop(true);
            try {
                win.setBackground(new Color(0, 0, 0, 0));
            } catch (Exception ignored) {}

            Dimension scr = Toolkit.getDefaultToolkit().getScreenSize();
            int[] saved = mem.uiPos();
            int x = saved != null ? Math.max(0, Math.min(scr.width - 130, saved[0])) : scr.width - 156;
            int y = saved != null ? Math.max(0, Math.min(scr.height - 170, saved[1])) : scr.height - 188;
            win.setLocation(x, y);

            canvas = new JPanel() {
                @Override
                protected void paintComponent(Graphics g) {
                    super.paintComponent(g);
                    drawRing((Graphics2D) g.create(), getWidth(), getHeight());
                }
            };
            canvas.setOpaque(false);
            canvas.setCursor(Cursor.getPredefinedCursor(Cursor.HAND_CURSOR));
            win.setContentPane(canvas);

            JPopupMenu menu = buildMenu();
            clickTimer = new Timer(230, e -> startVoiceToggle());
            clickTimer.setRepeats(false);

            MouseAdapter ma = new MouseAdapter() {
                @Override
                public void mousePressed(MouseEvent e) {
                    if (e.isPopupTrigger()) { menu.show(canvas, e.getX(), e.getY()); return; }
                    if (SwingUtilities.isLeftMouseButton(e)) {
                        dragStartScreen = e.getLocationOnScreen();
                        dragWinStart = win.getLocation();
                        dragged = false;
                    }
                }
                @Override
                public void mouseDragged(MouseEvent e) {
                    if (dragStartScreen == null || !SwingUtilities.isLeftMouseButton(e)) return;
                    Point now = e.getLocationOnScreen();
                    int dx = now.x - dragStartScreen.x;
                    int dy = now.y - dragStartScreen.y;
                    if (Math.hypot(dx, dy) > 5) {
                        dragged = true;
                        win.setLocation(dragWinStart.x + dx, dragWinStart.y + dy);
                    }
                }
                @Override
                public void mouseReleased(MouseEvent e) {
                    if (e.isPopupTrigger()) { menu.show(canvas, e.getX(), e.getY()); return; }
                    if (SwingUtilities.isLeftMouseButton(e)) {
                        if (dragged) {
                            mem.setUiPos(win.getX(), win.getY());
                        } else if (e.getClickCount() >= 2) {
                            clickTimer.stop();
                            showCmdBar();
                        } else if (e.getClickCount() == 1) {
                            clickTimer.restart();
                        }
                    }
                }
            };
            canvas.addMouseListener(ma);
            canvas.addMouseMotionListener(ma);

            // Sleek borderless quick-command bar (appears only on double-click)
            cmdBar = new JDialog((Frame) null, false);
            cmdBar.setUndecorated(true);
            cmdBar.setAlwaysOnTop(true);
            JPanel bp = new JPanel(new BorderLayout(6, 0));
            bp.setBackground(new Color(8, 16, 30));
            bp.setBorder(BorderFactory.createCompoundBorder(
                new LineBorder(new Color(0, 195, 255), 1, true),
                new EmptyBorder(7, 10, 7, 10)
            ));
            JLabel badge = new JLabel("JARVIS");
            badge.setForeground(new Color(0, 210, 255));
            badge.setFont(new Font("Segoe UI", Font.BOLD, 11));
            cmdField = new JTextField(24);
            cmdField.setBackground(new Color(8, 16, 30));
            cmdField.setForeground(new Color(230, 244, 255));
            cmdField.setCaretColor(new Color(0, 220, 255));
            cmdField.setBorder(null);
            cmdField.setFont(new Font("Segoe UI", Font.PLAIN, 13));
            cmdField.addActionListener(e -> {
                String txt = cmdField.getText().trim();
                cmdField.setText("");
                cmdBar.setVisible(false);
                if (!txt.isEmpty()) submitInput(txt, true);
            });
            bp.add(badge, BorderLayout.WEST);
            bp.add(cmdField, BorderLayout.CENTER);
            cmdBar.setContentPane(bp);
            cmdBar.pack();
            cmdBar.getRootPane().registerKeyboardAction(
                e -> cmdBar.setVisible(false),
                KeyStroke.getKeyStroke(KeyEvent.VK_ESCAPE, 0),
                JComponent.WHEN_IN_FOCUSED_WINDOW
            );

            // Sleek copy-able result card (appears only for longer outputs/errors)
            resCard = new JDialog((Frame) null, false);
            resCard.setUndecorated(true);
            resCard.setAlwaysOnTop(true);
            JPanel rp = new JPanel(new BorderLayout(0, 6));
            rp.setBackground(new Color(8, 15, 28));
            rp.setBorder(BorderFactory.createCompoundBorder(
                new LineBorder(new Color(0, 180, 255), 1, true),
                new EmptyBorder(10, 12, 10, 12)
            ));
            JPanel top = new JPanel(new BorderLayout(8, 0));
            top.setOpaque(false);
            resTitle = new JLabel("JARVIS");
            resTitle.setForeground(new Color(0, 215, 255));
            resTitle.setFont(new Font("Segoe UI", Font.BOLD, 12));
            JPanel btns = new JPanel(new FlowLayout(FlowLayout.RIGHT, 6, 0));
            btns.setOpaque(false);
            JButton copyBtn = miniBtn("Copy");
            copyBtn.addActionListener(e -> setClip(resArea.getText()));
            JButton closeBtn = miniBtn("×");
            closeBtn.addActionListener(e -> resCard.setVisible(false));
            btns.add(copyBtn);
            btns.add(closeBtn);
            top.add(resTitle, BorderLayout.WEST);
            top.add(btns, BorderLayout.EAST);

            resArea = new JTextArea(10, 42);
            resArea.setEditable(false);
            resArea.setLineWrap(true);
            resArea.setWrapStyleWord(true);
            resArea.setBackground(new Color(12, 22, 38));
            resArea.setForeground(new Color(225, 240, 255));
            resArea.setFont(new Font("Consolas", Font.PLAIN, 12));
            resArea.setBorder(new EmptyBorder(6, 8, 6, 8));
            JScrollPane sp = new JScrollPane(resArea);
            sp.setBorder(new LineBorder(new Color(20, 65, 95), 1));
            rp.add(top, BorderLayout.NORTH);
            rp.add(sp, BorderLayout.CENTER);
            resCard.setContentPane(rp);
            resCard.pack();
            resCard.getRootPane().registerKeyboardAction(
                e -> resCard.setVisible(false),
                KeyStroke.getKeyStroke(KeyEvent.VK_ESCAPE, 0),
                JComponent.WHEN_IN_FOCUSED_WINDOW
            );

            setupTray();

            animTimer = new Timer(40, e -> {
                double speed = switch (state) {
                    case THINKING -> 0.14;
                    case LISTENING -> 0.10;
                    case ACTING -> 0.12;
                    case SPEAKING -> 0.08;
                    case ERROR -> 0.09;
                    default -> 0.03;
                };
                phase += speed;
                canvas.repaint();
            });
            animTimer.start();
        }

        JButton miniBtn(String label) {
            JButton b = new JButton(label);
            b.setFocusPainted(false);
            b.setBackground(new Color(16, 42, 68));
            b.setForeground(new Color(190, 235, 255));
            b.setFont(new Font("Segoe UI", Font.BOLD, 11));
            b.setBorder(new EmptyBorder(3, 8, 3, 8));
            return b;
        }

        JPopupMenu buildMenu() {
            JPopupMenu m = new JPopupMenu();
            addItem(m, "Voice Listen / Send", () -> startVoiceToggle());
            addItem(m, "Command Bar (type / /god)", () -> showCmdBar());
            m.addSeparator();
            addItem(m, "Mode: AUTO", () -> handleCmd("/mode auto"));
            addItem(m, "Mode: CODE", () -> handleCmd("/mode code"));
            addItem(m, "Mode: DEEP", () -> handleCmd("/mode deep"));
            addItem(m, "Mode: LOCAL", () -> handleCmd("/mode local"));
            m.addSeparator();
            addItem(m, "Toggle Voice Output", () -> handleCmd("/voice " + (voiceOn ? "off" : "on")));
            addItem(m, "Toggle Critic Loop", () -> handleCmd("/critic " + (criticOn ? "off" : "on")));
            addItem(m, "Toggle Offline Mode", () -> handleCmd("/offline " + (offlineOn ? "off" : "on")));
            m.addSeparator();
            addItem(m, "View Memory", () -> handleCmd("/mem"));
            addItem(m, "View Skills", () -> handleCmd("/skills"));
            addItem(m, "View Reminders", () -> handleCmd("/reminders"));
            addItem(m, "Stop Current Task", () -> submitInput("/stop", false));
            m.addSeparator();
            addItem(m, "Exit JARVIS", () -> System.exit(0));
            return m;
        }

        void addItem(JPopupMenu m, String label, Runnable r) {
            JMenuItem it = new JMenuItem(label);
            it.addActionListener(e -> r.run());
            m.add(it);
        }

        void setupTray() {
            if (!SystemTray.isSupported()) return;
            try {
                BufferedImage ico = new BufferedImage(16, 16, BufferedImage.TYPE_INT_ARGB);
                Graphics2D g = ico.createGraphics();
                g.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON);
                g.setColor(new Color(4, 14, 28));
                g.fillOval(0, 0, 15, 15);
                g.setStroke(new BasicStroke(2f));
                g.setColor(new Color(0, 210, 255));
                g.drawOval(2, 2, 11, 11);
                g.dispose();

                PopupMenu pm = new PopupMenu();
                MenuItem open = new MenuItem("Open Command Bar");
                open.addActionListener(e -> SwingUtilities.invokeLater(this::showCmdBar));
                MenuItem toggle = new MenuItem("Show/Hide Ring");
                toggle.addActionListener(e -> SwingUtilities.invokeLater(() -> win.setVisible(!win.isVisible())));
                MenuItem exit = new MenuItem("Exit JARVIS");
                exit.addActionListener(e -> System.exit(0));
                pm.add(open);
                pm.add(toggle);
                pm.addSeparator();
                pm.add(exit);

                TrayIcon ti = new TrayIcon(ico, "JARVIS Brain", pm);
                ti.setImageAutoSize(true);
                ti.addActionListener(e -> SwingUtilities.invokeLater(this::showCmdBar));
                SystemTray.getSystemTray().add(ti);
            } catch (Exception ignored) {}
        }

        void showRing() { win.setVisible(true); }

        void showCmdBar() {
            Point loc = placeNearRing(cmdBar.getWidth(), cmdBar.getHeight());
            cmdBar.setLocation(loc);
            cmdBar.setVisible(true);
            cmdBar.toFront();
            cmdField.requestFocusInWindow();
        }

        void showResultCard(String title, String text) {
            SwingUtilities.invokeLater(() -> {
                resTitle.setText(title);
                resArea.setText(text);
                resArea.setCaretPosition(0);
                resCard.pack();
                Point loc = placeNearRing(resCard.getWidth(), resCard.getHeight());
                resCard.setLocation(loc);
                resCard.setVisible(true);
                resCard.toFront();
            });
        }

        Point placeNearRing(int w, int h) {
            Dimension scr = Toolkit.getDefaultToolkit().getScreenSize();
            int x = win.getX() - w - 10;
            if (x < 12) x = win.getX() + win.getWidth() + 10;
            if (x + w > scr.width - 12) x = Math.max(12, scr.width - w - 12);
            int y = win.getY() + (win.getHeight() - h) / 2;
            y = Math.max(12, Math.min(scr.height - h - 48, y));
            return new Point(x, y);
        }

        void setState(State s, String h) {
            state = s;
            hint = h == null ? "" : h;
            SwingUtilities.invokeLater(canvas::repaint);
        }

        void setTempHint(String h) {
            tempHint = h == null ? "" : h;
            tempHintUntil = System.currentTimeMillis() + 3500;
            SwingUtilities.invokeLater(canvas::repaint);
        }

        void drawRing(Graphics2D g, int w, int h) {
            try {
                g.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON);
                g.setRenderingHint(RenderingHints.KEY_RENDERING, RenderingHints.VALUE_RENDER_QUALITY);
                g.setRenderingHint(RenderingHints.KEY_STROKE_CONTROL, RenderingHints.VALUE_STROKE_PURE);

                double cx = w / 2.0, cy = h / 2.0;
                double pulse = Math.sin(phase * (state == State.LISTENING ? 2.4 : state == State.SPEAKING ? 2.8 : 1.0));
                int[] rgb = switch (state) {
                    case LISTENING -> new int[]{0, 255, 220};
                    case THINKING -> new int[]{50, 175, 255};
                    case ACTING -> new int[]{255, 195, 65};
                    case SPEAKING -> new int[]{0, 235, 255};
                    case ERROR -> new int[]{255, 85, 85};
                    default -> new int[]{0, 195, 255};
                };

                // Soft outer aura
                float glowR = (float) (54 + pulse * (state == State.IDLE ? 2 : 5));
                RadialGradientPaint aura = new RadialGradientPaint(
                    new Point2D.Double(cx, cy), Math.max(1f, glowR),
                    new float[]{0f, 0.65f, 1f},
                    new Color[]{new Color(rgb[0], rgb[1], rgb[2], 70), new Color(rgb[0], rgb[1], rgb[2], 32), new Color(rgb[0], rgb[1], rgb[2], 0)}
                );
                g.setPaint(aura);
                g.fill(new Ellipse2D.Double(cx - glowR, cy - glowR, glowR * 2, glowR * 2));

                // Dark translucent core disc
                double coreR = 39;
                RadialGradientPaint core = new RadialGradientPaint(
                    new Point2D.Double(cx, cy), (float) coreR,
                    new float[]{0f, 0.8f, 1f},
                    new Color[]{new Color(4, 16, 34, 215), new Color(2, 10, 24, 230), new Color(rgb[0], rgb[1], rgb[2], 95)}
                );
                g.setPaint(core);
                g.fill(new Ellipse2D.Double(cx - coreR, cy - coreR, coreR * 2, coreR * 2));

                // Primary glowing ring
                g.setStroke(new BasicStroke(2.6f));
                g.setColor(new Color(rgb[0], rgb[1], rgb[2], 235));
                g.draw(new Ellipse2D.Double(cx - 38, cy - 38, 76, 76));

                // Secondary fine segmented arc (rotates)
                double deg = Math.toDegrees(phase) % 360;
                g.setStroke(new BasicStroke(1.8f, BasicStroke.CAP_ROUND, BasicStroke.JOIN_ROUND));
                g.setColor(new Color(rgb[0], rgb[1], rgb[2], 190));
                g.draw(new Arc2D.Double(cx - 31, cy - 31, 62, 62, deg, 105, Arc2D.OPEN));
                g.draw(new Arc2D.Double(cx - 31, cy - 31, 62, 62, deg + 180, 95, Arc2D.OPEN));

                // Counter-rotating inner tech arc
                g.setStroke(new BasicStroke(1.2f, BasicStroke.CAP_ROUND, BasicStroke.JOIN_ROUND));
                g.setColor(new Color(180, 245, 255, 160));
                g.draw(new Arc2D.Double(cx - 24, cy - 24, 48, 48, -deg * 1.4, 70, Arc2D.OPEN));
                g.draw(new Arc2D.Double(cx - 24, cy - 24, 48, 48, -deg * 1.4 + 180, 70, Arc2D.OPEN));

                // Orbiting particle dots along outer rim
                for (int i = 0; i < 16; i++) {
                    double a = phase * 0.55 + i * (Math.PI * 2 / 16);
                    double pr = 44.5 + Math.sin(phase * 1.8 + i) * 1.6;
                    double px = cx + Math.cos(a) * pr;
                    double py = cy + Math.sin(a) * pr;
                    int alpha = 95 + (int) ((Math.sin(phase * 2 + i * 0.9) + 1) * 70);
                    g.setColor(new Color(rgb[0], rgb[1], rgb[2], Math.min(255, alpha)));
                    g.fill(new Ellipse2D.Double(px - 1.3, py - 1.3, 2.6, 2.6));
                }

                // Glowing inner core pulse
                double dotR = 7 + (state == State.IDLE ? pulse * 1.0 : pulse * 2.6);
                g.setColor(new Color(rgb[0], rgb[1], rgb[2], 220));
                g.fill(new Ellipse2D.Double(cx - dotR, cy - dotR, dotR * 2, dotR * 2));
                g.setColor(new Color(230, 252, 255, 230));
                g.fill(new Ellipse2D.Double(cx - 3.2, cy - 3.2, 6.4, 6.4));

                // Minimal bottom pill only while active (keeps idle ring completely clean)
                String activeLabel = !hint.isEmpty() ? hint
                    : (System.currentTimeMillis() < tempHintUntil ? tempHint : "");
                if (!activeLabel.isEmpty()) {
                    String shortLbl = trim(activeLabel, 18);
                    g.setFont(new Font("Segoe UI", Font.BOLD, 9));
                    FontMetrics fm = g.getFontMetrics();
                    int tw = fm.stringWidth(shortLbl) + 10;
                    int tx = (w - tw) / 2;
                    int ty = h - 18;
                    g.setColor(new Color(4, 14, 28, 215));
                    g.fill(new RoundRectangle2D.Double(tx, ty, tw, 15, 8, 8));
                    g.setColor(new Color(rgb[0], rgb[1], rgb[2], 220));
                    g.drawString(shortLbl, tx + 5, ty + 11);
                }
            } finally {
                g.dispose();
            }
        }
    }

    // ---- Multi-Model Router With Retry + Automatic Fallback Chain ----
    static class Llm {
        final HttpClient client = HttpClient.newBuilder()
            .connectTimeout(Duration.ofSeconds(15))
            .followRedirects(HttpClient.Redirect.NORMAL)
            .build();
        final String style = env("JARVIS_API_STYLE", "gemini").toLowerCase(); // gemini | openai
        final String apiKey = env("GEMINI_API_KEY", env("JARVIS_API_KEY", ""));
        final String baseModel = env("JARVIS_FAST_MODEL", env("JARVIS_MODEL", ""));
        final String geminiBase = env("JARVIS_GEMINI_BASE", "https://generativelanguage.googleapis.com/v1beta/models");
        final String openaiUrl = env("JARVIS_BASE_URL", "https://openrouter.ai/api/v1/chat/completions");
        final String localUrl = env("JARVIS_LOCAL_URL", "http://localhost:11434/v1/chat/completions");

        String modelFor(String mode) {
            return switch (mode) {
                case "LOCAL" -> env("JARVIS_LOCAL_MODEL", "");
                case "VISION" -> env("JARVIS_VISION_MODEL", baseModel);
                case "DEEP" -> env("JARVIS_DEEP_MODEL", env("JARVIS_CODE_MODEL", baseModel));
                case "CODE" -> env("JARVIS_CODE_MODEL", baseModel);
                default -> baseModel;
            };
        }

        List<String> fallbackChain(String mode) {
            if (offlineOn) return List.of("LOCAL");
            return switch (mode) {
                case "VISION" -> List.of("VISION", "FAST", "CODE", "DEEP");
                case "DEEP" -> List.of("DEEP", "CODE", "FAST");
                case "CODE" -> List.of("CODE", "DEEP", "FAST");
                case "LOCAL" -> List.of("LOCAL", "FAST");
                default -> List.of("FAST", "CODE");
            };
        }

        String callWithFallback(String primary, String sys, List<Msg> msgs, boolean jsonMode) throws Exception {
            Exception lastErr = null;
            Set<String> tried = new HashSet<>();
            for (String mode : fallbackChain(primary)) {
                if (cancelFlag.get()) throw new RuntimeException("Cancelled");
                String model = modelFor(mode);
                if (model.isBlank()) continue;
                boolean isLocal = mode.equals("LOCAL");
                String sig = (isLocal ? localUrl : style) + "|" + model;
                if (!tried.add(sig)) continue;
                if (!isLocal && apiKey.isBlank()) continue;

                int maxAttempts = tried.size() == 1 ? 2 : 1;
                for (int attempt = 1; attempt <= maxAttempts; attempt++) {
                    try {
                        return callOnce(mode, model, sys, msgs, jsonMode);
                    } catch (Exception e) {
                        lastErr = e;
                        String em = e.getMessage() == null ? "" : e.getMessage();
                        boolean transientErr = em.contains("HTTP 429") || em.contains("HTTP 5") || em.toLowerCase().contains("timed out");
                        if (attempt < maxAttempts && transientErr && !cancelFlag.get()) {
                            Thread.sleep(1200);
                            continue;
                        }
                        break;
                    }
                }
            }
            if (lastErr != null) throw lastErr;
            throw new IllegalStateException("No configured model/API key found. Set GEMINI_API_KEY and JARVIS_MODEL.");
        }

        String callOnce(String mode, String model, String sys, List<Msg> msgs, boolean jsonMode) throws Exception {
            boolean useOpenAi = mode.equals("LOCAL") || style.equals("openai");
            if (useOpenAi) {
                String url = mode.equals("LOCAL") ? localUrl : openaiUrl;
                String body = buildOpenAi(model, sys, msgs);
                HttpRequest.Builder rb = HttpRequest.newBuilder(URI.create(url))
                    .timeout(Duration.ofSeconds(60))
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString(body, StandardCharsets.UTF_8));
                if (!mode.equals("LOCAL") && !apiKey.isBlank()) rb.header("Authorization", "Bearer " + apiKey);
                HttpResponse<String> resp = client.send(rb.build(), HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
                if (resp.statusCode() != 200) throw new RuntimeException("HTTP " + resp.statusCode() + ": " + trim(resp.body(), 350));
                return parseOpenAi(resp.body());
            } else {
                String url = geminiBase + "/" + model + ":generateContent";
                String body = buildGemini(sys, msgs, jsonMode);
                HttpRequest req = HttpRequest.newBuilder(URI.create(url))
                    .timeout(Duration.ofSeconds(60))
                    .header("Content-Type", "application/json")
                    .header("x-goog-api-key", apiKey)
                    .POST(HttpRequest.BodyPublishers.ofString(body, StandardCharsets.UTF_8))
                    .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
                if (resp.statusCode() == 400 && jsonMode && resp.body().toLowerCase().contains("mime")) {
                    return callOnce(mode, model, sys, msgs, false);
                }
                if (resp.statusCode() != 200) throw new RuntimeException("HTTP " + resp.statusCode() + ": " + trim(resp.body(), 350));
                return parseGemini(resp.body());
            }
        }

        String buildGemini(String sys, List<Msg> msgs, boolean jsonMode) {
            Map<String, Object> root = new LinkedHashMap<>();
            root.put("system_instruction", Map.of("parts", List.of(Map.of("text", sys))));
            List<Object> contents = new ArrayList<>();
            for (Msg m : msgs) {
                String role = m.role().equals("assistant") ? "model" : "user";
                List<Object> parts = new ArrayList<>();
                parts.add(Map.of("text", m.text()));
                if (role.equals("user") && m.imgB64() != null) {
                    parts.add(Map.of("inline_data", Map.of("mime_type", "image/jpeg", "data", m.imgB64())));
                }
                if (role.equals("user") && m.audioB64() != null) {
                    parts.add(Map.of("inline_data", Map.of("mime_type", "audio/wav", "data", m.audioB64())));
                }
                contents.add(Map.of("role", role, "parts", parts));
            }
            root.put("contents", contents);
            Map<String, Object> cfg = new LinkedHashMap<>();
            cfg.put("temperature", 0.2);
            if (jsonMode) cfg.put("responseMimeType", "application/json");
            root.put("generationConfig", cfg);
            return Json.toJson(root);
        }

        @SuppressWarnings("unchecked")
        String parseGemini(String raw) {
            Map<String, Object> root = (Map<String, Object>) Json.parse(raw);
            List<Object> cands = (List<Object>) root.get("candidates");
            if (cands == null || cands.isEmpty()) throw new RuntimeException("No candidates: " + trim(raw, 250));
            Map<String, Object> content = (Map<String, Object>) ((Map<String, Object>) cands.get(0)).get("content");
            List<Object> parts = content == null ? null : (List<Object>) content.get("parts");
            if (parts == null) throw new RuntimeException("Empty parts: " + trim(raw, 250));
            StringBuilder sb = new StringBuilder();
            for (Object po : parts) {
                Map<String, Object> part = (Map<String, Object>) po;
                if (Boolean.TRUE.equals(part.get("thought"))) continue;
                Object t = part.get("text");
                if (t instanceof String s) sb.append(s);
            }
            String out = sb.toString().trim();
            if (out.isEmpty()) throw new RuntimeException("Blank model text: " + trim(raw, 250));
            return out;
        }

        String buildOpenAi(String model, String sys, List<Msg> msgs) {
            Map<String, Object> root = new LinkedHashMap<>();
            root.put("model", model);
            root.put("temperature", 0.2);
            List<Object> list = new ArrayList<>();
            list.add(Map.of("role", "system", "content", sys));
            for (Msg m : msgs) {
                if (m.imgB64() != null && m.role().equals("user")) {
                    List<Object> content = List.of(
                        Map.of("type", "text", "text", m.text()),
                        Map.of("type", "image_url", "image_url", Map.of("url", "data:image/jpeg;base64," + m.imgB64()))
                    );
                    list.add(Map.of("role", "user", "content", content));
                } else {
                    list.add(Map.of("role", m.role(), "content", m.text()));
                }
            }
            root.put("messages", list);
            return Json.toJson(root);
        }

        @SuppressWarnings("unchecked")
        String parseOpenAi(String raw) {
            Map<String, Object> root = (Map<String, Object>) Json.parse(raw);
            List<Object> choices = (List<Object>) root.get("choices");
            if (choices == null || choices.isEmpty()) throw new RuntimeException("No choices: " + trim(raw, 250));
            Map<String, Object> msg = (Map<String, Object>) ((Map<String, Object>) choices.get(0)).get("message");
            Object c = msg == null ? null : msg.get("content");
            if (c instanceof String s && !s.isBlank()) return s.trim();
            if (c instanceof List<?> parts) {
                StringBuilder sb = new StringBuilder();
                for (Object po : parts) {
                    if (po instanceof Map<?, ?> pm && pm.get("text") instanceof String s) sb.append(s);
                }
                if (!sb.isEmpty()) return sb.toString().trim();
            }
            throw new RuntimeException("Empty message content: " + trim(raw, 250));
        }

        static String env(String k, String def) {
            String v = System.getenv(k);
            return (v == null || v.isBlank()) ? def : v.trim();
        }
    }

    // ---- Thread-Safe Persistent Memory + Reminders + HUD Position ----
    static class Memory {
        final List<String> facts = new ArrayList<>();
        final List<String> lessons = new ArrayList<>();
        final Map<String, String> skills = new LinkedHashMap<>();
        final List<Map<String, Object>> reminders = new ArrayList<>();
        int[] uiPos = null;

        @SuppressWarnings("unchecked")
        synchronized void load() {
            if (!Files.exists(MEM_FILE)) return;
            try {
                Map<String, Object> root = (Map<String, Object>) Json.parse(Files.readString(MEM_FILE, StandardCharsets.UTF_8));
                if (root.get("facts") instanceof List<?> fl) {
                    for (Object o : fl) if (o instanceof String s) facts.add(s);
                }
                if (root.get("lessons") instanceof List<?> ll) {
                    for (Object o : ll) if (o instanceof String s) lessons.add(s);
                }
                if (root.get("skills") instanceof Map<?, ?> sm) {
                    sm.forEach((k, v) -> skills.put(String.valueOf(k), String.valueOf(v)));
                }
                if (root.get("reminders") instanceof List<?> rl) {
                    for (Object o : rl) {
                        if (o instanceof Map<?, ?> rm && rm.get("at") instanceof Number num && rm.get("msg") instanceof String s) {
                            Map<String, Object> entry = new LinkedHashMap<>();
                            entry.put("at", num.longValue());
                            entry.put("msg", s);
                            reminders.add(entry);
                        }
                    }
                }
                if (root.get("ui") instanceof Map<?, ?> um && um.get("x") instanceof Number nx && um.get("y") instanceof Number ny) {
                    uiPos = new int[]{nx.intValue(), ny.intValue()};
                }
            } catch (Exception e) {
                System.out.println("[WARN] Memory file corrupt, backing up: " + e.getMessage());
                try { Files.move(MEM_FILE, Path.of("jarvis_mem.json.bak"), StandardCopyOption.REPLACE_EXISTING); } catch (IOException ignored) {}
            }
        }

        synchronized void save() {
            try {
                Map<String, Object> root = new LinkedHashMap<>();
                root.put("facts", facts);
                root.put("lessons", lessons);
                root.put("skills", skills);
                root.put("reminders", reminders);
                if (uiPos != null) {
                    Map<String, Object> ui = new LinkedHashMap<>();
                    ui.put("x", uiPos[0]);
                    ui.put("y", uiPos[1]);
                    root.put("ui", ui);
                }
                Path tmp = Path.of("jarvis_mem.json.tmp");
                Files.writeString(tmp, Json.toJson(root), StandardCharsets.UTF_8);
                try {
                    Files.move(tmp, MEM_FILE, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
                } catch (AtomicMoveNotSupportedException e) {
                    Files.move(tmp, MEM_FILE, StandardCopyOption.REPLACE_EXISTING);
                }
            } catch (Exception e) {
                System.out.println("[WARN] Memory save failed: " + e.getMessage());
            }
        }

        synchronized int[] uiPos() { return uiPos == null ? null : new int[]{uiPos[0], uiPos[1]}; }
        synchronized void setUiPos(int x, int y) { uiPos = new int[]{x, y}; save(); }
        synchronized void putSkill(String k, String v) { skills.put(k, v); save(); }
        synchronized Map<String, String> skillsSnapshot() { return new LinkedHashMap<>(skills); }

        synchronized void addFact(String f) {
            String c = f.trim();
            if (c.isEmpty() || facts.stream().anyMatch(x -> x.equalsIgnoreCase(c))) return;
            facts.add(c);
            while (facts.size() > 250) facts.remove(0);
            save();
        }

        synchronized void addLesson(String l) {
            String c = l.trim();
            if (c.isEmpty() || lessons.stream().anyMatch(x -> x.equalsIgnoreCase(c))) return;
            lessons.add(c);
            while (lessons.size() > 150) lessons.remove(0);
            save();
        }

        synchronized void addReminder(long atMs, String msg) {
            Map<String, Object> entry = new LinkedHashMap<>();
            entry.put("at", atMs);
            entry.put("msg", msg);
            reminders.add(entry);
            save();
        }

        synchronized List<String> popDueReminders(long nowMs) {
            List<String> due = new ArrayList<>();
            boolean changed = false;
            Iterator<Map<String, Object>> it = reminders.iterator();
            while (it.hasNext()) {
                Map<String, Object> r = it.next();
                long at = ((Number) r.get("at")).longValue();
                if (at <= nowMs) {
                    due.add(String.valueOf(r.get("msg")));
                    it.remove();
                    changed = true;
                }
            }
            if (changed) save();
            return due;
        }

        synchronized String listReminders() {
            if (reminders.isEmpty()) return "Koi upcoming reminder nahi hai.";
            StringBuilder sb = new StringBuilder();
            for (Map<String, Object> r : reminders) {
                long at = ((Number) r.get("at")).longValue();
                String when = LocalDateTime.ofInstant(Instant.ofEpochMilli(at), ZoneId.systemDefault()).format(TIME_FMT);
                sb.append("- ").append(when).append(": ").append(r.get("msg")).append("\n");
            }
            return sb.toString().trim();
        }

        synchronized String summary() {
            StringBuilder sb = new StringBuilder();
            sb.append("Facts: ").append(facts.size())
              .append(" | Lessons: ").append(lessons.size())
              .append(" | Skills: ").append(skills.size())
              .append(" | Reminders: ").append(reminders.size()).append("\n\n");
            int fs = Math.max(0, facts.size() - 6);
            for (int i = fs; i < facts.size(); i++) sb.append("[F] ").append(facts.get(i)).append("\n");
            int ls = Math.max(0, lessons.size() - 6);
            for (int i = ls; i < lessons.size(); i++) sb.append("[L] ").append(lessons.get(i)).append("\n");
            return sb.toString().trim();
        }

        synchronized String recall(String query) {
            Set<String> qw = new HashSet<>();
            for (String w : query.toLowerCase().split("[^a-z0-9]+")) {
                if (w.length() >= 3) qw.add(w);
            }
            StringBuilder sb = new StringBuilder();
            sb.append("Facts:\n");
            for (String s : pick(facts, qw, 10, 15)) sb.append("- ").append(s).append("\n");
            sb.append("Lessons (avoid past mistakes):\n");
            for (String s : pick(lessons, qw, 8, 10)) sb.append("- ").append(s).append("\n");
            sb.append("Saved Skills:\n");
            if (skills.isEmpty()) sb.append("(none)\n");
            else skills.forEach((k, v) -> sb.append("- ").append(k).append(": ").append(v).append("\n"));
            return sb.toString();
        }

        List<String> pick(List<String> src, Set<String> qw, int recentN, int matchedN) {
            LinkedHashSet<String> out = new LinkedHashSet<>();
            for (int i = src.size() - 1; i >= Math.max(0, src.size() - recentN); i--) out.add(src.get(i));
            List<String> ranked = new ArrayList<>();
            for (String s : src) if (score(s, qw) > 0) ranked.add(s);
            ranked.sort((a, b) -> Integer.compare(score(b, qw), score(a, qw)));
            for (int i = 0; i < Math.min(matchedN, ranked.size()); i++) out.add(ranked.get(i));
            return new ArrayList<>(out);
        }

        int score(String text, Set<String> qw) {
            String low = text.toLowerCase();
            int sc = 0;
            for (String w : qw) if (low.contains(w)) sc++;
            return sc;
        }
    }

    // ---- Balanced JSON Extractor With Trailing-Comma Repair ----
    static Map<String, Object> extractJson(String raw) {
        if (raw == null) return null;
        int len = raw.length();
        for (int start = 0; start < len; start++) {
            if (raw.charAt(start) != '{') continue;
            int depth = 0;
            boolean inStr = false, esc = false;
            for (int i = start; i < len; i++) {
                char c = raw.charAt(i);
                if (inStr) {
                    if (esc) esc = false;
                    else if (c == '\\') esc = true;
                    else if (c == '"') inStr = false;
                } else {
                    if (c == '"') inStr = true;
                    else if (c == '{') depth++;
                    else if (c == '}') {
                        depth--;
                        if (depth == 0) {
                            String slice = raw.substring(start, i + 1);
                            Map<String, Object> parsed = tryParseObj(slice);
                            if (parsed != null) return parsed;
                            parsed = tryParseObj(stripTrailingCommas(slice));
                            if (parsed != null) return parsed;
                            break;
                        }
                    }
                }
            }
        }
        return null;
    }

    @SuppressWarnings("unchecked")
    static Map<String, Object> tryParseObj(String s) {
        try {
            Object obj = Json.parse(s);
            if (obj instanceof Map<?, ?> m) return (Map<String, Object>) m;
        } catch (Exception ignored) {}
        return null;
    }

    static String stripTrailingCommas(String s) {
        StringBuilder out = new StringBuilder(s.length());
        boolean inStr = false, esc = false;
        int n = s.length();
        for (int i = 0; i < n; i++) {
            char c = s.charAt(i);
            if (inStr) {
                out.append(c);
                if (esc) esc = false;
                else if (c == '\\') esc = true;
                else if (c == '"') inStr = false;
            } else if (c == '"') {
                inStr = true;
                out.append(c);
            } else if (c == ',') {
                int j = i + 1;
                while (j < n && Character.isWhitespace(s.charAt(j))) j++;
                if (j < n && (s.charAt(j) == '}' || s.charAt(j) == ']')) continue;
                out.append(c);
            } else {
                out.append(c);
            }
        }
        return out.toString();
    }

    // ---- Zero-Dependency JSON Parser & Serializer ----
    static class Json {
        static Object parse(String s) {
            Parser p = new Parser(s);
            Object v = p.value();
            p.ws();
            if (p.i != p.n) throw new IllegalArgumentException("Trailing chars at " + p.i);
            return v;
        }

        static String toJson(Object v) {
            StringBuilder sb = new StringBuilder();
            write(v, sb);
            return sb.toString();
        }

        private static void write(Object v, StringBuilder sb) {
            if (v == null) { sb.append("null"); return; }
            if (v instanceof Boolean || v instanceof Long || v instanceof Integer) { sb.append(v); return; }
            if (v instanceof Number num) {
                double d = num.doubleValue();
                sb.append(Double.isFinite(d) ? num.toString() : "null");
                return;
            }
            if (v instanceof String s) { esc(s, sb); return; }
            if (v instanceof Map<?, ?> m) {
                sb.append('{');
                boolean first = true;
                for (var e : m.entrySet()) {
                    if (!first) sb.append(',');
                    first = false;
                    esc(String.valueOf(e.getKey()), sb);
                    sb.append(':');
                    write(e.getValue(), sb);
                }
                sb.append('}');
                return;
            }
            if (v instanceof Collection<?> col) {
                sb.append('[');
                boolean first = true;
                for (Object item : col) {
                    if (!first) sb.append(',');
                    first = false;
                    write(item, sb);
                }
                sb.append(']');
                return;
            }
            esc(String.valueOf(v), sb);
        }

        private static void esc(String s, StringBuilder sb) {
            sb.append('"');
            for (int i = 0; i < s.length(); i++) {
                char c = s.charAt(i);
                switch (c) {
                    case '"' -> sb.append("\\\"");
                    case '\\' -> sb.append("\\\\");
                    case '\b' -> sb.append("\\b");
                    case '\f' -> sb.append("\\f");
                    case '\n' -> sb.append("\\n");
                    case '\r' -> sb.append("\\r");
                    case '\t' -> sb.append("\\t");
                    default -> {
                        if (c < 0x20) sb.append(String.format("\\u%04x", (int) c));
                        else sb.append(c);
                    }
                }
            }
            sb.append('"');
        }

        private static class Parser {
            final String s;
            final int n;
            int i = 0;

            Parser(String s) { this.s = s; this.n = s.length(); }

            void ws() {
                while (i < n) {
                    char c = s.charAt(i);
                    if (c == ' ' || c == '\t' || c == '\r' || c == '\n') i++;
                    else break;
                }
            }

            Object value() {
                ws();
                if (i >= n) throw new IllegalArgumentException("Unexpected end of JSON");
                char c = s.charAt(i);
                if (c == '{') return obj();
                if (c == '[') return arr();
                if (c == '"') return str();
                if (c == 't') { kw("true"); return Boolean.TRUE; }
                if (c == 'f') { kw("false"); return Boolean.FALSE; }
                if (c == 'n') { kw("null"); return null; }
                if (c == '-' || (c >= '0' && c <= '9')) return num();
                throw new IllegalArgumentException("Unexpected char '" + c + "' at " + i);
            }

            void kw(String w) {
                if (!s.startsWith(w, i)) throw new IllegalArgumentException("Expected " + w + " at " + i);
                i += w.length();
            }

            Map<String, Object> obj() {
                i++;
                Map<String, Object> m = new LinkedHashMap<>();
                ws();
                if (i < n && s.charAt(i) == '}') { i++; return m; }
                while (true) {
                    ws();
                    if (i >= n || s.charAt(i) != '"') throw new IllegalArgumentException("Expected key string at " + i);
                    String k = str();
                    ws();
                    if (i >= n || s.charAt(i) != ':') throw new IllegalArgumentException("Expected ':' at " + i);
                    i++;
                    m.put(k, value());
                    ws();
                    if (i >= n) throw new IllegalArgumentException("Unclosed object");
                    char c = s.charAt(i++);
                    if (c == '}') break;
                    if (c != ',') throw new IllegalArgumentException("Expected ',' or '}' at " + (i - 1));
                }
                return m;
            }

            List<Object> arr() {
                i++;
                List<Object> list = new ArrayList<>();
                ws();
                if (i < n && s.charAt(i) == ']') { i++; return list; }
                while (true) {
                    list.add(value());
                    ws();
                    if (i >= n) throw new IllegalArgumentException("Unclosed array");
                    char c = s.charAt(i++);
                    if (c == ']') break;
                    if (c != ',') throw new IllegalArgumentException("Expected ',' or ']' at " + (i - 1));
                }
                return list;
            }

            String str() {
                i++;
                StringBuilder sb = new StringBuilder();
                while (i < n) {
                    char c = s.charAt(i++);
                    if (c == '"') return sb.toString();
                    if (c == '\\') {
                        if (i >= n) throw new IllegalArgumentException("Bad escape");
                        char e = s.charAt(i++);
                        switch (e) {
                            case '"' -> sb.append('"');
                            case '\\' -> sb.append('\\');
                            case '/' -> sb.append('/');
                            case 'b' -> sb.append('\b');
                            case 'f' -> sb.append('\f');
                            case 'n' -> sb.append('\n');
                            case 'r' -> sb.append('\r');
                            case 't' -> sb.append('\t');
                            case 'u' -> {
                                if (i + 4 > n) throw new IllegalArgumentException("Bad unicode escape");
                                sb.append((char) Integer.parseInt(s.substring(i, i + 4), 16));
                                i += 4;
                            }
                            default -> throw new IllegalArgumentException("Invalid escape \\" + e);
                        }
                    } else {
                        sb.append(c);
                    }
                }
                throw new IllegalArgumentException("Unclosed string");
            }

            Number num() {
                int st = i;
                if (s.charAt(i) == '-') i++;
                int ds = i;
                while (i < n && Character.isDigit(s.charAt(i))) i++;
                if (i == ds) throw new IllegalArgumentException("Invalid number at " + st);
                boolean flt = false;
                if (i < n && s.charAt(i) == '.') {
                    flt = true;
                    i++;
                    int fs = i;
                    while (i < n && Character.isDigit(s.charAt(i))) i++;
                    if (i == fs) throw new IllegalArgumentException("Invalid fraction at " + st);
                }
                if (i < n && (s.charAt(i) == 'e' || s.charAt(i) == 'E')) {
                    flt = true;
                    i++;
                    if (i < n && (s.charAt(i) == '+' || s.charAt(i) == '-')) i++;
                    int es = i;
                    while (i < n && Character.isDigit(s.charAt(i))) i++;
                    if (i == es) throw new IllegalArgumentException("Invalid exponent at " + st);
                }
                String tok = s.substring(st, i);
                if (flt) return Double.parseDouble(tok);
                try { return Long.parseLong(tok); } catch (NumberFormatException e) { return Double.parseDouble(tok); }
            }
        }
    }
}