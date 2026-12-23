import java.awt.*;
import java.awt.datatransfer.DataFlavor;
import java.awt.datatransfer.StringSelection;
import java.awt.datatransfer.UnsupportedFlavorException;
import java.awt.event.*;
import java.awt.geom.*;
import java.awt.image.BufferedImage;
import java.io.*;
import java.net.URI;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.time.*;
import java.time.format.DateTimeFormatter;
import java.util.*;
import java.util.List;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;
import java.util.regex.Matcher;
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

public class JarvisUnifiedBrain {
    static final boolean IS_WIN = System.getProperty("os.name", "").toLowerCase().contains("win");
    static final Path MEM_FILE = Path.of("jarvis_unified_mem.json");
    static final Path SKILL_DIR = Path.of("jarvis_unified_skills");
    static final Path WORK_DIR = Path.of("jarvis_unified_workspace");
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
    static final Pattern CODE_FENCE = Pattern.compile("(?s)```(?:java)?\\s*(.*?)```");
    static final Pattern PUB_TYPE = Pattern.compile(
        "\\bpublic\\s+(?:final\\s+|abstract\\s+|sealed\\s+)?(?:class|interface|record|enum)\\s+([A-Za-z_][A-Za-z0-9_]*)"
    );
    static final DateTimeFormatter TIME_FMT = DateTimeFormatter.ofPattern("dd MMM HH:mm");

    static final BufferedReader IN = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
    static final Memory mem = new Memory();
    static final Llm llm = new Llm();
    static final VadRec vad = new VadRec();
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
            Auto.stop();
            stopSpeech();
            scheduler.shutdownNow();
            mem.save();
        }));

        startReminderLoop();
        Auto.start();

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
            System.out.println("=== JARVIS UNIFIED BRAIN STARTED (Java 21) ===");
            System.out.println("Style: " + llm.style + " | Hotkeys: Ctrl+Alt+Space (Voice), Ctrl+Alt+O (Cmd), Ctrl+Alt+S (Stop)");
            checkSetupWarning(true);
            new CountDownLatch(1).await();
        } else {
            runCli();
        }
    }

    static void checkSetupWarning(boolean popup) {
        String warn = null;
        if (offlineOn && llm.modelFor("LOCAL").isBlank()) {
            warn = "JARVIS_LOCAL_MODEL env var set nahi hai.\n\nPowerShell me set karein:\n$env:JARVIS_LOCAL_URL=\"http://localhost:11434/v1/chat/completions\"\n$env:JARVIS_LOCAL_MODEL=\"apna-local-model-name\"";
        } else if (!offlineOn && llm.style.equals("gemini") && llm.apiKey.isBlank()) {
            warn = "GEMINI_API_KEY env var set nahi hai.\n\nPowerShell me set karein:\n$env:GEMINI_API_KEY=\"APNI_KEY\"\n$env:JARVIS_MODEL=\"APNA_ACTIVE_MODEL_ID\"";
        } else if (!offlineOn && llm.style.equals("openai") && llm.apiKey.isBlank()) {
            warn = "JARVIS_API_KEY env var set nahi hai (OpenAI-compatible mode).\n\nPowerShell me set karein:\n$env:JARVIS_API_KEY=\"APNI_KEY\"\n$env:JARVIS_MODEL=\"APNA_MODEL_ID\"";
        } else if (!offlineOn && llm.baseModel.isBlank()) {
            warn = "JARVIS_MODEL env var set nahi hai.\n\nPowerShell me set karein:\n$env:JARVIS_MODEL=\"APNA_ACTIVE_MODEL_ID\"";
        }
        if (warn != null) {
            if (popup && !cliMode) showResult("Jarvis Setup Required", warn);
            else System.out.println("[WARN] " + warn.replace('\n', ' '));
        }
    }

    static void runCli() throws Exception {
        System.out.println("=== JARVIS UNIFIED BRAIN CLI (Java 21) ===");
        System.out.println("Style: " + llm.style + " | OS: " + (IS_WIN ? "Windows" : System.getProperty("os.name")));
        System.out.println("Commands: /god <task> | /swarm <task> | /eval [run|list|add|java|del|reset-best]");
        System.out.println("          /auto [status|level|loop|clip|ui|watch downloads|every|daily|del|clear|audit]");
        System.out.println("          /fix <note> | /learn <fact> | /skills | /mem | /reminders");
        System.out.println("          /mode auto|fast|code|deep|vision|local | /voice on|off | /critic on|off | /offline on|off | /stop | /exit\n");
        checkSetupWarning(false);

        while (true) {
            System.out.print("\nYou> ");
            String line = IN.readLine();
            if (line == null) break;
            line = line.trim();
            if (line.isEmpty()) continue;
            if (line.equalsIgnoreCase("/exit")) {
                Auto.stop();
                break;
            }
            submitInput(line, false);
        }
        System.out.println("Jarvis stopped.");
    }

    static void submitInput(String line, boolean async) {
        String s = line.trim();
        if (s.isEmpty()) return;
        if (s.equalsIgnoreCase("/stop")) {
            cancelFlag.set(true);
            Auto.abortVoice();
            stopSpeech();
            notifyOut("Stopped", "Active task aur voice cancelled.");
            return;
        }
        if (Auto.handleCmd(s)) return;
        if (Swarm.handleCmd(s, async)) return;
        if (handleCmd(s)) return;

        final boolean useCouncil = s.toLowerCase().startsWith("/god ");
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
        String low = line.toLowerCase();
        if (low.startsWith("/fix ")) {
            String note = line.substring(5).trim();
            if (!note.isEmpty()) {
                mem.addLesson("Fix for [" + (lastGoal.isEmpty() ? "general" : trim(lastGoal, 60)) + "]: " + note);
                notifyOut("Learned", "Fix permanent memory me save ho gaya.");
            }
            return true;
        }
        if (low.startsWith("/learn ")) {
            String f = line.substring(7).trim();
            if (!f.isEmpty()) {
                mem.addFact(f);
                notifyOut("Saved", "Fact permanent memory me save ho gaya.");
            }
            return true;
        }
        if (low.equals("/skills")) {
            Map<String, String> sk = mem.skillsSnapshot();
            if (sk.isEmpty()) notifyOut("Skills", "Abhi koi custom skill saved nahi hai.");
            else {
                StringBuilder sb = new StringBuilder();
                sk.forEach((k, v) -> sb.append("- ").append(k).append(": ").append(v).append("\n"));
                notifyOut("Saved Skills", sb.toString().trim());
            }
            return true;
        }
        if (low.equals("/mem")) {
            notifyOut("Jarvis Memory", mem.summary());
            return true;
        }
        if (low.equals("/reminders")) {
            notifyOut("Reminders", mem.listReminders());
            return true;
        }
        if (low.startsWith("/voice ")) {
            voiceOn = low.endsWith("on");
            if (!voiceOn) stopSpeech();
            notifyOut("Voice", voiceOn ? "Voice ON" : "Voice OFF");
            return true;
        }
        if (low.startsWith("/critic ")) {
            criticOn = low.endsWith("on");
            notifyOut("Critic", criticOn ? "Critic ON" : "Critic OFF");
            return true;
        }
        if (low.startsWith("/offline ")) {
            offlineOn = low.endsWith("on");
            notifyOut("Offline", offlineOn ? "Offline local mode ON" : "Offline local mode OFF");
            return true;
        }
        if (low.startsWith("/mode ")) {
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
        Auto.toggleHandsFreeVoice();
    }

    // ---- Dual-Perspective Council Mode (/god) ----
    static void runCouncil(String goal) {
        if (!busy.compareAndSet(false, true)) {
            notifyOut("Busy", "Ek task pehle se chal raha hai.");
            return;
        }
        cancelFlag.set(false);
        lastGoal = goal;
        Auto.audit("COUNCIL_START", trim(goal, 100));
        setState(State.THINKING, "Council thinking...");
        try {
            String memCtx = "LIVE CONTEXT:\n" + Auto.liveContext() + "\n\nMEMORY:\n" + mem.recall(goal);
            String draftA;
            String draftB;
            try (var ex = Executors.newVirtualThreadPerTaskExecutor()) {
                Future<String> fa = ex.submit(() -> llm.callWithFallback(
                    offlineOn ? "LOCAL" : "DEEP",
                    "You are Jarvis Architect. Solve with first-principles logic, edge cases, security, and exact steps.\n" + memCtx,
                    List.of(new Msg("user", goal, null, null)),
                    false
                ));
                Future<String> fb = ex.submit(() -> llm.callWithFallback(
                    offlineOn ? "LOCAL" : "CODE",
                    "You are Jarvis Pragmatist. Give the cleanest, fastest, bug-free practical solution and catch hidden traps.\n" + memCtx,
                    List.of(new Msg("user", goal, null, null)),
                    false
                ));
                draftA = fa.get(70, TimeUnit.SECONDS);
                draftB = fb.get(70, TimeUnit.SECONDS);
            }
            if (cancelFlag.get()) return;
            String finalAns = llm.callWithFallback(
                offlineOn ? "LOCAL" : "DEEP",
                "You are Jarvis Synthesizer. Merge both drafts into ONE sharpest, bug-free, direct final answer in the user's language (Roman Hindi/Hinglish if user wrote that). Eliminate fluff and resolve contradictions.",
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
            Auto.audit("COUNCIL_DONE", trim(goal, 80));
            deliverFinal("Jarvis Council", finalAns, trim(finalAns.replaceAll("\\s+", " "), 180));
        } catch (Exception e) {
            setState(State.ERROR, "Council error");
            notifyOut("Council Error", String.valueOf(e.getMessage()));
            resetIdleLater();
        } finally {
            busy.set(false);
            cancelFlag.set(false);
            if (!speaking) setState(State.IDLE, "");
        }
    }

    // ---- Main Autonomous Assistant Loop (18 Tools + Vision + Audio + Critic) ----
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
            ? "USER SENT VOICE AUDIO. Understand Hindi/Hinglish/English intent, transcribe briefly into JSON field 'heard', then execute the right tool action.\n"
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
                    notifyOut("LLM Error", String.valueOf(e.getMessage()));
                    speak("Model call fail hua, setup check karo.");
                    resetIdleLater();
                    return;
                }

                stripOldMedia(history);
                history.add(new Msg("assistant", raw, null, null));

                Map<String, Object> act = extractJson(raw);
                if (act == null || !act.containsKey("tool")) {
                    badJson++;
                    if (badJson >= 2) {
                        deliverFinal("Jarvis", raw, trim(raw, 160));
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
                    deliverFinal("Jarvis", ans, !say.isBlank() ? say : trim(ans, 160));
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

            deliverFinal("Jarvis", "Max steps reached. Console logs aur jarvis_unified_audit.log me last actions saved hain.", "Max steps ho gaye, log check karo.");
        } finally {
            busy.set(false);
            cancelFlag.set(false);
            if (!speaking) setState(State.IDLE, "");
        }
    }

    static void deliverFinal(String title, String text, String spoken) {
        Auto.recordTurn(lastGoal, text);
        System.out.println("\nJarvis> " + text);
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
        if (hasAny(s, "plan", "design", "architecture", "why", "compare", "debug", "build", "analyze", "fix", "god", "swarm")) return "DEEP";
        return "FAST";
    }

    static String buildSys(String goal) {
        return """
            You are Jarvis, a real Windows desktop AI assistant (not a chatbot).
            Reply with ONLY ONE valid JSON object per turn. No markdown fences, no extra prose.
            Schema:
            {"thought":"brief plan","heard":"optional voice transcript","mode":"FAST|CODE|DEEP|VISION|LOCAL","tool":"<name>","arg":"<string>","code":"<optional multiline text/code/script>","say":"<short 1-line Hinglish voice summary>"}

            Tools:
            - open: arg = app alias (intellij, chrome, notepad, explorer, cmd, powershell, calc), https URL, or local file path.
            - shell: arg = Windows PowerShell command (destructive commands trigger confirm).
            - screen: captures current laptop screen and attaches it as an image next turn.
            - window: returns active foreground window title.
            - clip: reads clipboard text.
            - set_clip: arg = text to copy into clipboard.
            - ui_action: desktop input (safe paste/hotkey auto-runs in AUTO mode; clicks confirm unless uiAuto is ON).
                * arg = "paste", code = text to paste at cursor.
                * arg = "hotkey|ctrl+s" (supports ctrl, alt, shift, win, enter, esc, tab, space, f1-f12, a-z, 0-9).
                * arg = "click|x,y" (screen pixel coords).
            - list_dir: arg = folder path (defaults to current folder).
            - read_file: arg = file path (max 12k chars).
            - write_file: arg = file path, code = content (jarvis_unified_workspace auto-runs in AUTO mode; outside asks confirm).
            - verify_java: compiles Java code with javac to catch real errors! arg = file.java, code = optional Java source.
            - web_fetch: arg = http/https URL (returns stripped page text, max 8k chars).
            - learn: arg = durable user fact, preference, or correction to remember permanently.
            - remind: arg = "minutes|message" to schedule persistent voice+popup reminder, or "list" to view upcoming.
            - skill_add: creates reusable PowerShell skill (AST syntax-checked first, always asks confirm). arg = "skill_name|short description", code = .ps1 script starting with param($arg = '').
            - skill_run: runs saved skill. arg = "skill_name" or "skill_name|single_arg".
            - council: runs dual-perspective deep analysis on arg = tough problem statement.
            - finish: arg = final concise answer (put code/details here), say = short 1-line spoken Hinglish confirmation.

            Rules:
            - Prefer acting & verifying over guessing. Use verify_java when writing non-trivial Java code.
            - Match the user's language (Roman Hindi / Hinglish / English). Keep 'say' crisp and conversational.
            - If user teaches or corrects you, call learn immediately.

            LIVE CONTEXT & RECENT SESSION:
            """ + Auto.liveContext() + "\n\nMEMORY & SKILLS:\n" + mem.recall(goal);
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
                case "window" -> !Auto.activeWin.isBlank() ? Auto.activeWin : activeWindow();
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
            public class JarvisUnifiedWin {
              [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
              [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr h, StringBuilder s, int c);
            }
            '@
            $sb = New-Object System.Text.StringBuilder 256
            [void][JarvisUnifiedWin]::GetWindowTextW([JarvisUnifiedWin]::GetForegroundWindow(), $sb, 256)
            $sb.ToString()
            """;
        return runPs(ps, false);
    }

    static String readClip() throws Exception {
        if (GraphicsEnvironment.isHeadless()) return "ERROR: headless environment";
        String txt = Auto.readClipSafe();
        return txt.isEmpty() ? "(clipboard empty or non-text)" : trim(txt, 5000);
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
            Matcher m = PUB_TYPE.matcher(code);
            String fn;
            if (m.find()) {
                fn = m.group(1) + ".java";
            } else {
                String rawName = arg.isBlank() ? "JarvisCheck.java" : arg.trim();
                fn = Path.of(rawName).getFileName().toString();
                if (!fn.endsWith(".java")) fn += ".java";
            }
            src = WORK_DIR.resolve(fn);
            Files.writeString(src, code, StandardCharsets.UTF_8);
        } else {
            if (arg == null || arg.isBlank()) return "ERROR: give Java file path or code.";
            src = Path.of(arg.trim());
            if (!Files.exists(src)) return "ERROR: file not found -> " + src;
        }
        Path tmpOut = Files.createTempDirectory("jarvis_unified_javac_");
        try {
            String res = execProcess(new ProcessBuilder("javac", "-d", tmpOut.toString(), src.toAbsolutePath().toString()), 25);
            if (res.startsWith("DONE (exit 0)")) return "COMPILE_OK: " + src.toAbsolutePath();
            return "JAVAC_OUTPUT:\n" + res;
        } finally {
            deleteTree(tmpOut);
        }
    }

    static String webFetch(String url) throws Exception {
        String u = url.trim();
        if (!u.startsWith("http://") && !u.startsWith("https://")) return "ERROR: only http/https URLs allowed";
        URI uri = URI.create(u);
        if (uri.getHost() == null) return "ERROR: invalid URL host";
        HttpRequest req = HttpRequest.newBuilder(uri)
            .timeout(Duration.ofSeconds(15))
            .header("User-Agent", "JarvisAssistant/3.0")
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
                    if (!cliMode) showResult("Jarvis Reminder", m);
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
                    if (!busy.get() && !vad.isRecording()) setState(State.IDLE, "");
                }
            }
        });
    }

    static boolean confirm(String msg) {
        if (Auto.autoApprove(msg)) return true;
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
            JOptionPane pane = new JOptionPane(sp, JOptionPane.WARNING_MESSAGE, JOptionPane.YES_NO_OPTION);
            JDialog dialog = pane.createDialog(null, "Jarvis Security Gate");
            dialog.setAlwaysOnTop(true);
            dialog.setLocationRelativeTo(null);
            dialog.setVisible(true);
            Object val = pane.getValue();
            dialog.dispose();
            res[0] = Integer.valueOf(JOptionPane.YES_OPTION).equals(val);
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
            if (!busy.get() && !vad.isRecording() && !speaking) setState(State.IDLE, "");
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

    static void deleteTree(Path root) {
        if (root == null) return;
        try (var walk = Files.walk(root)) {
            walk.sorted(Comparator.reverseOrder()).forEach(p -> {
                try { Files.deleteIfExists(p); } catch (IOException ignored) {}
            });
        } catch (IOException ignored) {}
    }

    static String asStr(Object o) {
        return o == null ? "" : String.valueOf(o).trim();
    }

    static String trim(String s, int max) {
        if (s == null) return "";
        return s.length() <= max ? s : s.substring(0, max) + "...";
    }

    static void atomicWrite(Path target, String content) {
        try {
            Path tmp = Path.of(target.toString() + ".tmp");
            Files.writeString(tmp, content, StandardCharsets.UTF_8);
            try {
                Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
            } catch (AtomicMoveNotSupportedException e) {
                Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING);
            }
        } catch (Exception e) {
            System.out.println("[WARN] Save failed for " + target + ": " + e.getMessage());
        }
    }

    // ---- Hands-Free Voice Activity Detector (Adaptive Silence Auto-Stop) ----
    interface AudioDone { void onWav(String wavB64); }

    static class VadRec {
        final AtomicBoolean active = new AtomicBoolean(false);
        final AudioFormat fmt = new AudioFormat(16000f, 16, 1, true, false);
        TargetDataLine line;
        ByteArrayOutputStream pcm;
        AudioDone callback;

        boolean isRecording() { return active.get(); }

        boolean start(boolean isFollowUp, AudioDone onDone) {
            if (active.get()) return true;
            try {
                DataLine.Info info = new DataLine.Info(TargetDataLine.class, fmt);
                if (!AudioSystem.isLineSupported(info)) return false;
                TargetDataLine tdl = (TargetDataLine) AudioSystem.getLine(info);
                tdl.open(fmt);
                tdl.start();
                synchronized (this) {
                    line = tdl;
                    pcm = new ByteArrayOutputStream();
                    callback = onDone;
                    active.set(true);
                }
                Thread.ofVirtual().start(() -> captureLoop(tdl, isFollowUp));
                return true;
            } catch (Exception e) {
                abort();
                return false;
            }
        }

        void captureLoop(TargetDataLine tdl, boolean isFollowUp) {
            byte[] buf = new byte[4096];
            long startMs = System.currentTimeMillis();
            long lastVoiceMs = startMs;
            double noiseSum = 0;
            int noiseChunks = 0;
            double threshold = 600.0;
            int loudStreak = 0;
            boolean heardSpeech = false;
            long noSpeechLimit = isFollowUp ? 6000 : 7500;

            while (active.get()) {
                int n;
                try {
                    n = tdl.read(buf, 0, buf.length);
                } catch (Exception e) {
                    break;
                }
                if (n <= 0) continue;
                int even = n & ~1;
                synchronized (this) {
                    if (pcm != null && even > 0) pcm.write(buf, 0, even);
                }
                double rms = computeRms(buf, even);
                long now = System.currentTimeMillis();

                if (noiseChunks < 3) {
                    noiseSum += Math.min(rms, 1200.0);
                    noiseChunks++;
                    double avg = noiseSum / noiseChunks;
                    threshold = Math.min(2400.0, Math.max(420.0, avg * 2.6));
                } else if (rms >= threshold) {
                    loudStreak++;
                    lastVoiceMs = now;
                    if (loudStreak >= 2) heardSpeech = true;
                } else {
                    loudStreak = 0;
                }

                if (!heardSpeech && now - startMs > noSpeechLimit) {
                    discardAndFinish();
                    return;
                }
                if (heardSpeech && now - lastVoiceMs > 1400) break;
                if (now - startMs > 25_000) break;
            }
            if (active.get()) complete(heardSpeech);
        }

        void finishNow() { complete(true); }

        void discardAndFinish() {
            AudioDone cb;
            synchronized (this) {
                if (!active.getAndSet(false)) return;
                closeLine();
                pcm = null;
                cb = callback;
                callback = null;
            }
            if (cb != null) cb.onWav(null);
        }

        void complete(boolean sendIfEnough) {
            byte[] raw;
            AudioDone cb;
            synchronized (this) {
                if (!active.getAndSet(false)) return;
                closeLine();
                raw = (pcm == null || !sendIfEnough) ? new byte[0] : pcm.toByteArray();
                pcm = null;
                cb = callback;
                callback = null;
            }
            String b64 = null;
            if (raw.length >= 9600) {
                try (AudioInputStream ais = new AudioInputStream(new ByteArrayInputStream(raw), fmt, raw.length / fmt.getFrameSize());
                     ByteArrayOutputStream wav = new ByteArrayOutputStream()) {
                    AudioSystem.write(ais, AudioFileFormat.Type.WAVE, wav);
                    b64 = Base64.getEncoder().encodeToString(wav.toByteArray());
                } catch (Exception ignored) {}
            }
            if (cb != null) cb.onWav(b64);
        }

        void abort() {
            synchronized (this) {
                active.set(false);
                closeLine();
                pcm = null;
                callback = null;
            }
        }

        private void closeLine() {
            try {
                if (line != null) { line.stop(); line.close(); }
            } catch (Exception ignored) {}
            line = null;
        }

        private double computeRms(byte[] buf, int len) {
            long sumSq = 0;
            int samples = len / 2;
            for (int i = 0; i + 1 < len; i += 2) {
                int lo = buf[i] & 0xFF;
                int hi = buf[i + 1];
                short s = (short) ((hi << 8) | lo);
                sumSq += (long) s * s;
            }
            return samples > 0 ? Math.sqrt((double) sumSq / samples) : 0;
        }
    }

    // ---- 100% Automation Engine: Hotkeys + Context + Queue + Watchers + Routines + Sentinel ----
    static class Auto {
        static final Path AUTO_FILE = Path.of("jarvis_unified_auto.json");
        static final Path AUDIT_FILE = Path.of("jarvis_unified_audit.log");
        static final Path INBOX_DIR = WORK_DIR.resolve("inbox");
        static final DateTimeFormatter HHMM = DateTimeFormatter.ofPattern("HH:mm");
        static final DateTimeFormatter STAMP = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

        static final Pattern SECRET_PAT = Pattern.compile(
            "(AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z_-]{16,}|ghp_[0-9A-Za-z]{20,}|Bearer\\s+[A-Za-z0-9._-]{16,}|(?i)(password|passwd|api[_-]?key|secret|token)\\s*[:=]\\s*\\S+)"
        );
        static final Pattern STACK_PAT = Pattern.compile(
            "(Exception in thread|\\b[A-Z]\\w*(Exception|Error)\\b\\s*:|\\bat\\s+[a-z0-9_.]+\\([A-Za-z0-9_]+\\.java:\\d+\\))"
        );
        static final Pattern HARD_BLOCK_PAT = Pattern.compile(
            "(?i)(format|diskpart|bcdedit|reg\\s+delete|shutdown|restart-computer|remove-item|\\brmdir\\b|\\bdel\\s|\\brm\\s|git\\s+push|set-executionpolicy|invoke-expression|\\biex\\b|curl|wget|\\bnetsh\\b|taskkill\\s+/f|stop-process|clear-content)"
        );
        static final Pattern BAD_HOTKEY_PAT = Pattern.compile("(?i)(alt\\+f4|win\\+r|win\\+x|ctrl\\+alt\\+del)");

        static final AtomicBoolean started = new AtomicBoolean(false);
        static final AtomicBoolean running = new AtomicBoolean(false);
        static final AtomicBoolean stopLoopByUser = new AtomicBoolean(false);
        static final BlockingQueue<Job> queue = new LinkedBlockingQueue<>();
        static final Deque<Turn> session = new ArrayDeque<>();
        static final Map<String, Long> alertCooldown = new ConcurrentHashMap<>();
        static final Map<Path, Long> fileDebounce = new ConcurrentHashMap<>();
        static final List<Routine> routines = new ArrayList<>();

        static volatile String autoLevel = "AUTO"; // SAFE | AUTO
        static volatile boolean clipWatch = true;
        static volatile boolean watchDownloads = false;
        static volatile boolean continuousVoice = false;
        static volatile boolean uiAuto = false;
        static volatile String activeWin = "";
        static volatile String lastClipRaw = "";
        static volatile String lastErrorClip = "";
        static volatile Process daemonProc = null;
        static volatile WatchService watchSvc = null;
        static volatile int routineSeq = 1;

        record Job(String source, String goal, String audioB64, boolean fromVoice) {}
        record Turn(long ts, String goal, String summary) {}

        static class Routine {
            String id, kind, val, goal;
            long lastRun;
            boolean enabled;
            Routine(String id, String kind, String val, String goal, long lastRun, boolean enabled) {
                this.id = id; this.kind = kind; this.val = val; this.goal = goal; this.lastRun = lastRun; this.enabled = enabled;
            }
        }

        static void start() {
            if (!started.compareAndSet(false, true)) return;
            running.set(true);
            try { Files.createDirectories(INBOX_DIR); } catch (IOException ignored) {}
            loadConfig();
            startDispatcher();
            if (IS_WIN) startWinDaemon();
            startFolderWatcher();
            startMonitorLoops();
            audit("SYSTEM", "JarvisAuto started | level=" + autoLevel + " | hotkeys=Ctrl+Alt+Space/O/S");
            System.out.println("[AUTO] Ready | Voice=Ctrl+Alt+Space | Cmd=Ctrl+Alt+O | Stop=Ctrl+Alt+S | Inbox=" + INBOX_DIR.toAbsolutePath());
        }

        static void stop() {
            running.set(false);
            stopLoopByUser.set(true);
            vad.abort();
            Process dp = daemonProc;
            if (dp != null && dp.isAlive()) dp.destroyForcibly();
            WatchService ws = watchSvc;
            if (ws != null) {
                try { ws.close(); } catch (IOException ignored) {}
            }
            saveConfig();
        }

        static void abortVoice() {
            stopLoopByUser.set(true);
            vad.abort();
        }

        static void toggleHandsFreeVoice() {
            if (vad.isRecording()) {
                vad.finishNow();
                return;
            }
            if (busy.get()) {
                if (!cliMode && hud != null) hud.setTempHint("Busy - wait");
                return;
            }
            if (offlineOn || !llm.style.equals("gemini")) {
                setState(State.ERROR, "Voice needs Gemini");
                showResult("Voice Input", "Hands-free audio input Gemini API mode me chalta hai.\nCtrl+Alt+O se type command use kar sakte ho.");
                resetIdleLater();
                return;
            }
            stopLoopByUser.set(false);
            if (speaking) {
                stopSpeech();
                try { Thread.sleep(250); } catch (InterruptedException ignored) {}
            }
            startVadCapture(false);
        }

        static void startVadCapture(boolean isFollowUp) {
            if (!running.get() || stopLoopByUser.get() || busy.get() || vad.isRecording()) return;
            boolean ok = vad.start(isFollowUp, audioB64 -> {
                if (audioB64 == null) {
                    if (!busy.get()) setState(State.IDLE, "");
                    return;
                }
                setState(State.THINKING, "Voice queued...");
                enqueue("VOICE", "Listen to the user's audio command carefully and execute it as Jarvis.", audioB64, true);
            });
            if (ok) {
                setState(State.LISTENING, isFollowUp ? "Speak follow-up..." : "Listening (auto-send)...");
            } else {
                setState(State.ERROR, "Mic unavailable");
                if (!isFollowUp) showResult("Mic Error", "Microphone open nahi hua. Ctrl+Alt+O se command bar use karo.");
                resetIdleLater();
            }
        }

        static void enqueue(String source, String goal, String audioB64, boolean fromVoice) {
            if (goal == null || goal.isBlank()) return;
            if (queue.size() >= 12) {
                audit("QUEUE_DROP", source + " | " + trim(goal, 80));
                return;
            }
            queue.offer(new Job(source, goal.trim(), audioB64, fromVoice));
            audit("QUEUED", source + " | " + trim(goal, 80));
        }

        static void startDispatcher() {
            Thread.ofVirtual().start(() -> {
                while (running.get()) {
                    try {
                        Job job = queue.poll(1, TimeUnit.SECONDS);
                        if (job == null) continue;
                        while (running.get() && (busy.get() || vad.isRecording())) {
                            Thread.sleep(300);
                        }
                        if (!running.get()) break;

                        audit("RUN", job.source() + " | " + trim(job.goal(), 100));
                        if (job.audioB64() != null) {
                            runAgent(job.goal(), job.audioB64());
                        } else if (job.goal().toLowerCase().startsWith("/god ")) {
                            runCouncil(job.goal().substring(5).trim());
                        } else if (job.goal().toLowerCase().startsWith("/swarm ")) {
                            Swarm.runSwarm(job.goal().substring(7).trim());
                        } else {
                            runAgent(job.goal(), null);
                        }

                        if (job.fromVoice() && continuousVoice && !stopLoopByUser.get() && !cliMode) {
                            long waitEnd = System.currentTimeMillis() + 25_000;
                            while (running.get() && !stopLoopByUser.get() && speaking && System.currentTimeMillis() < waitEnd) {
                                Thread.sleep(200);
                            }
                            if (running.get() && !stopLoopByUser.get() && !busy.get()) {
                                Thread.sleep(450);
                                startVadCapture(true);
                            }
                        }
                    } catch (InterruptedException e) {
                        break;
                    } catch (Exception e) {
                        audit("DISPATCH_ERR", String.valueOf(e.getMessage()));
                    }
                }
            });
        }

        static void recordTurn(String goal, String answer) {
            if (goal == null || goal.isBlank()) return;
            synchronized (session) {
                long now = System.currentTimeMillis();
                session.removeIf(t -> now - t.ts() > 20 * 60_000L);
                session.addLast(new Turn(now, trim(goal.replaceAll("\\s+", " "), 160),
                                         trim(String.valueOf(answer).replaceAll("\\s+", " "), 220)));
                while (session.size() > 8) session.removeFirst();
            }
        }

        static void clearSession() {
            synchronized (session) { session.clear(); }
        }

        static String liveContext() {
            StringBuilder sb = new StringBuilder();
            sb.append("AutoLevel: ").append(autoLevel)
              .append(" | Queue: ").append(queue.size())
              .append(" | Inbox: ").append(INBOX_DIR.toAbsolutePath()).append("\n");
            if (!activeWin.isBlank()) sb.append("ActiveWindow: ").append(trim(activeWin, 120)).append("\n");
            String clip = readClipSafe();
            if (!clip.isBlank()) {
                if (SECRET_PAT.matcher(clip).find()) sb.append("Clipboard: [redacted - secret-like]\n");
                else sb.append("Clipboard: ").append(trim(clip.replaceAll("\\s+", " "), 320)).append("\n");
            }
            synchronized (session) {
                long now = System.currentTimeMillis();
                session.removeIf(t -> now - t.ts() > 20 * 60_000L);
                if (!session.isEmpty()) {
                    sb.append("RecentSession:\n");
                    int idx = 0;
                    for (Turn t : session) {
                        if (idx++ < Math.max(0, session.size() - 5)) continue;
                        sb.append("- U: ").append(t.goal()).append(" -> A: ").append(t.summary()).append("\n");
                    }
                }
            }
            return sb.toString().trim();
        }

        static boolean autoApprove(String confirmMsg) {
            if (confirmMsg == null) return false;
            if (!"AUTO".equalsIgnoreCase(autoLevel)) {
                audit("ASK_SAFE", trim(confirmMsg.replace("\n", " "), 120));
                return false;
            }
            if (confirmMsg.startsWith("SELF-UPGRADE SKILL:") || confirmMsg.startsWith("Skill arg looks risky:")) {
                audit("ASK_SKILL", trim(confirmMsg.replace("\n", " "), 100));
                return false;
            }
            if (confirmMsg.startsWith("RISKY COMMAND:")) {
                if (HARD_BLOCK_PAT.matcher(confirmMsg).find()) {
                    audit("ASK_RISKY", trim(confirmMsg.replace("\n", " "), 120));
                    return false;
                }
                audit("AUTO_ALLOW_CMD", trim(confirmMsg.replace("\n", " "), 120));
                return true;
            }
            if (confirmMsg.startsWith("WRITE FILE:")) {
                String[] lines = confirmMsg.split("\n");
                if (lines.length >= 2) {
                    try {
                        Path p = Path.of(lines[1].trim()).toAbsolutePath().normalize();
                        Path safe = WORK_DIR.toAbsolutePath().normalize();
                        if (p.startsWith(safe)) {
                            audit("AUTO_ALLOW_WRITE", p.toString());
                            return true;
                        }
                    } catch (Exception ignored) {}
                }
                audit("ASK_WRITE_OUTSIDE", trim(confirmMsg.replace("\n", " "), 120));
                return false;
            }
            if (confirmMsg.startsWith("DESKTOP UI ACTION:")) {
                boolean isPaste = confirmMsg.contains("Type: paste");
                boolean isSafeKey = confirmMsg.contains("Type: hotkey") && !BAD_HOTKEY_PAT.matcher(confirmMsg).find();
                if (isPaste || isSafeKey || uiAuto) {
                    audit("AUTO_ALLOW_UI", trim(confirmMsg.replace("\n", " "), 120));
                    return true;
                }
                audit("ASK_UI", trim(confirmMsg.replace("\n", " "), 120));
                return false;
            }
            return false;
        }

        static boolean handleCmd(String line) {
            if (line.equalsIgnoreCase("/exit")) {
                stop();
                System.exit(0);
                return true;
            }
            if (!line.toLowerCase().startsWith("/auto")) return false;
            String rest = line.length() > 5 ? line.substring(5).trim() : "status";
            String low = rest.toLowerCase();

            if (low.equals("list") || low.equals("status")) {
                notifyOut("Jarvis Automation", statusText());
                return true;
            }
            if (low.equals("clear")) {
                clearSession();
                notifyOut("Session", "Short-term session memory cleared.");
                return true;
            }
            if (low.equals("audit")) {
                notifyOut("Audit Log", readAuditTail(18));
                return true;
            }
            if (low.startsWith("level ")) {
                String lv = rest.substring(6).trim().toUpperCase();
                if (lv.equals("SAFE") || lv.equals("AUTO")) {
                    autoLevel = lv;
                    saveConfig();
                    notifyOut("Auto Level", "Set to " + autoLevel);
                } else notifyOut("Usage", "/auto level safe | auto");
                return true;
            }
            if (low.startsWith("loop ")) {
                continuousVoice = low.endsWith("on");
                saveConfig();
                notifyOut("Continuous Voice", continuousVoice ? "ON (auto follow-up)" : "OFF");
                return true;
            }
            if (low.startsWith("clip ")) {
                clipWatch = low.endsWith("on");
                saveConfig();
                notifyOut("Clipboard Watch", clipWatch ? "ON" : "OFF");
                return true;
            }
            if (low.startsWith("ui ")) {
                uiAuto = low.endsWith("on");
                saveConfig();
                notifyOut("Auto Mouse Click", uiAuto ? "ON" : "OFF (confirm)");
                return true;
            }
            if (low.startsWith("watch downloads ")) {
                watchDownloads = low.endsWith("on");
                saveConfig();
                restartWatcher();
                notifyOut("Downloads Watcher", watchDownloads ? "ON" : "OFF");
                return true;
            }
            if (low.startsWith("every ")) {
                String[] p = rest.substring(6).trim().split("\\s+", 2);
                if (p.length < 2) { notifyOut("Usage", "/auto every <minutes> <task>"); return true; }
                try {
                    long mins = Long.parseLong(p[0]);
                    if (mins < 1 || mins > 10080) throw new IllegalArgumentException();
                    Routine r = addRoutine("interval", String.valueOf(mins), p[1].trim());
                    notifyOut("Routine Added", r.id + ": every " + mins + "m -> " + r.goal);
                } catch (Exception e) {
                    notifyOut("Usage", "Minutes 1..10080 do. Example: /auto every 60 check disk space");
                }
                return true;
            }
            if (low.startsWith("daily ")) {
                String[] p = rest.substring(6).trim().split("\\s+", 2);
                if (p.length < 2) { notifyOut("Usage", "/auto daily <HH:mm> <task>"); return true; }
                try {
                    LocalTime t = LocalTime.parse(p[0], HHMM);
                    Routine r = addRoutine("daily", t.format(HHMM), p[1].trim());
                    notifyOut("Routine Added", r.id + ": daily " + r.val + " -> " + r.goal);
                } catch (Exception e) {
                    notifyOut("Usage", "Time HH:mm (24h) do. Example: /auto daily 09:30 open intellij");
                }
                return true;
            }
            if (low.startsWith("del ")) {
                String id = rest.substring(4).trim();
                boolean removed;
                synchronized (routines) { removed = routines.removeIf(r -> r.id.equalsIgnoreCase(id)); }
                saveConfig();
                notifyOut("Routine", removed ? "Deleted " + id : "Not found: " + id);
                return true;
            }
            notifyOut("Auto Commands",
                "/auto status | /auto level auto|safe | /auto loop on|off | /auto clip on|off\n" +
                "/auto ui on|off | /auto watch downloads on|off | /auto clear | /auto audit\n" +
                "/auto every <min> <task> | /auto daily <HH:mm> <task> | /auto del <id>");
            return true;
        }

        static Routine addRoutine(String kind, String val, String goal) {
            Routine r;
            synchronized (routines) {
                r = new Routine("r" + (routineSeq++), kind, val, goal, 0L, true);
                routines.add(r);
            }
            saveConfig();
            return r;
        }

        static String statusText() {
            StringBuilder sb = new StringBuilder();
            sb.append("Level: ").append(autoLevel)
              .append(" | LoopVoice: ").append(continuousVoice ? "ON" : "OFF")
              .append(" | ClipWatch: ").append(clipWatch ? "ON" : "OFF")
              .append(" | DownloadsWatch: ").append(watchDownloads ? "ON" : "OFF")
              .append(" | Queue: ").append(queue.size()).append("\n")
              .append("Hotkeys: Ctrl+Alt+Space (Voice) | Ctrl+Alt+O (Cmd) | Ctrl+Alt+S (Stop)\n")
              .append("ActiveWin: ").append(activeWin.isBlank() ? "(tracking)" : activeWin).append("\n\n")
              .append("Routines:\n");
            synchronized (routines) {
                if (routines.isEmpty()) sb.append("(none)");
                else for (Routine r : routines) {
                    sb.append("- ").append(r.id).append(" [").append(r.kind).append(" ").append(r.val).append("] ").append(r.goal).append("\n");
                }
            }
            return sb.toString().trim();
        }

        static void startWinDaemon() {
            Thread.ofVirtual().start(() -> {
                String ps = """
                    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
                    $ErrorActionPreference = 'Stop'
                    Add-Type @'
                    using System;
                    using System.Text;
                    using System.Runtime.InteropServices;
                    public class JarvisUnifiedNative {
                        [StructLayout(LayoutKind.Sequential)] public struct POINT { public int x; public int y; }
                        [StructLayout(LayoutKind.Sequential)] public struct MSG {
                            public IntPtr hwnd; public uint message; public UIntPtr wParam; public IntPtr lParam; public uint time; public POINT pt;
                        }
                        [DllImport("user32.dll")] public static extern bool RegisterHotKey(IntPtr hWnd, int id, uint fsModifiers, uint vk);
                        [DllImport("user32.dll")] public static extern bool UnregisterHotKey(IntPtr hWnd, int id);
                        [DllImport("user32.dll")] public static extern int GetMessage(out MSG lpMsg, IntPtr hWnd, uint wMsgFilterMin, uint wMsgFilterMax);
                        [DllImport("user32.dll")] public static extern UIntPtr SetTimer(IntPtr hWnd, UIntPtr nIDEvent, uint uElapse, IntPtr lpTimerFunc);
                        [DllImport("user32.dll")] public static extern bool KillTimer(IntPtr hWnd, UIntPtr uIDEvent);
                        [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
                        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr hWnd, StringBuilder text, int count);
                    }
                    '@
                    $mod = [uint32]0x4003
                    if (-not [JarvisUnifiedNative]::RegisterHotKey([IntPtr]::Zero, 1, $mod, [uint32]0x20)) { [Console]::Out.WriteLine("ERR:HOTKEY_VOICE_BUSY"); [Console]::Out.Flush() }
                    if (-not [JarvisUnifiedNative]::RegisterHotKey([IntPtr]::Zero, 2, $mod, [uint32]0x4F)) { [Console]::Out.WriteLine("ERR:HOTKEY_CMD_BUSY"); [Console]::Out.Flush() }
                    if (-not [JarvisUnifiedNative]::RegisterHotKey([IntPtr]::Zero, 3, $mod, [uint32]0x53)) { [Console]::Out.WriteLine("ERR:HOTKEY_STOP_BUSY"); [Console]::Out.Flush() }
                    [Console]::Out.WriteLine("READY"); [Console]::Out.Flush()
                    $tid = [JarvisUnifiedNative]::SetTimer([IntPtr]::Zero, [UIntPtr]::Zero, [uint32]2000, [IntPtr]::Zero)
                    $last = ""
                    $msg = New-Object JarvisUnifiedNative+MSG
                    try {
                        while ([JarvisUnifiedNative]::GetMessage([ref]$msg, [IntPtr]::Zero, 0, 0) -gt 0) {
                            if ($msg.message -eq 0x0312) {
                                $id = $msg.wParam.ToUInt64()
                                if ($id -eq 1) { [Console]::Out.WriteLine("HK:VOICE"); [Console]::Out.Flush() }
                                elseif ($id -eq 2) { [Console]::Out.WriteLine("HK:CMD"); [Console]::Out.Flush() }
                                elseif ($id -eq 3) { [Console]::Out.WriteLine("HK:STOP"); [Console]::Out.Flush() }
                            } elseif ($msg.message -eq 0x0113) {
                                $h = [JarvisUnifiedNative]::GetForegroundWindow()
                                if ($h -ne [IntPtr]::Zero) {
                                    $sb = New-Object System.Text.StringBuilder 256
                                    [void][JarvisUnifiedNative]::GetWindowTextW($h, $sb, 256)
                                    $t = $sb.ToString().Replace("`r", " ").Replace("`n", " ").Trim()
                                    if ($t -ne $last -and $t.Length -gt 0) {
                                        $last = $t
                                        [Console]::Out.WriteLine("WIN:" + $t)
                                        [Console]::Out.Flush()
                                    }
                                }
                            }
                        }
                    } finally {
                        if ($tid -ne [UIntPtr]::Zero) { [void][JarvisUnifiedNative]::KillTimer([IntPtr]::Zero, $tid) }
                        [void][JarvisUnifiedNative]::UnregisterHotKey([IntPtr]::Zero, 1)
                        [void][JarvisUnifiedNative]::UnregisterHotKey([IntPtr]::Zero, 2)
                        [void][JarvisUnifiedNative]::UnregisterHotKey([IntPtr]::Zero, 3)
                    }
                    """;
                try {
                    Path script = Path.of(System.getProperty("java.io.tmpdir"), "jarvis_daemon.ps1");
                    Files.writeString(script, ps, StandardCharsets.UTF_8);
                    ProcessBuilder pb = new ProcessBuilder(
                        "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script.toAbsolutePath().toString()
                    );
                    pb.redirectErrorStream(true);
                    Process p = pb.start();
                    daemonProc = p;
                    try (BufferedReader br = new BufferedReader(new InputStreamReader(p.getInputStream(), StandardCharsets.UTF_8))) {
                        String line;
                        while (running.get() && (line = br.readLine()) != null) {
                            if (line.equals("HK:VOICE")) toggleHandsFreeVoice();
                            else if (line.equals("HK:CMD")) {
                                if (!cliMode && hud != null) SwingUtilities.invokeLater(() -> hud.showCmdBar());
                            } else if (line.equals("HK:STOP")) submitInput("/stop", false);
                            else if (line.startsWith("WIN:")) activeWin = line.substring(4).trim();
                            else if (line.startsWith("ERR:") || line.equals("READY")) System.out.println("[DAEMON] " + line);
                        }
                    }
                } catch (Exception e) {
                    System.out.println("[DAEMON ERR] " + e.getMessage());
                }
            });
        }

        static synchronized void restartWatcher() {
            WatchService ws = watchSvc;
            if (ws != null) {
                try { ws.close(); } catch (IOException ignored) {}
            }
            startFolderWatcher();
        }

        static void startFolderWatcher() {
            Thread.ofVirtual().start(() -> {
                try (WatchService ws = FileSystems.getDefault().newWatchService()) {
                    watchSvc = ws;
                    Map<WatchKey, Path> keyMap = new ConcurrentHashMap<>();
                    keyMap.put(INBOX_DIR.register(ws, StandardWatchEventKinds.ENTRY_CREATE, StandardWatchEventKinds.ENTRY_MODIFY), INBOX_DIR);

                    if (watchDownloads) {
                        Path dl = Path.of(System.getProperty("user.home"), "Downloads");
                        if (Files.isDirectory(dl)) keyMap.put(dl.register(ws, StandardWatchEventKinds.ENTRY_CREATE), dl);
                    }

                    while (running.get()) {
                        WatchKey key = ws.take();
                        Path dir = keyMap.get(key);
                        if (dir == null) { key.reset(); continue; }
                        for (WatchEvent<?> ev : key.pollEvents()) {
                            if (ev.kind() == StandardWatchEventKinds.OVERFLOW) continue;
                            @SuppressWarnings("unchecked")
                            Path name = ((WatchEvent<Path>) ev).context();
                            Path full = dir.resolve(name);
                            if (shouldIgnoreFile(full)) continue;
                            long now = System.currentTimeMillis();
                            Long prev = fileDebounce.put(full, now);
                            if (prev != null && now - prev < 1500) continue;
                            boolean isInbox = dir.equals(INBOX_DIR);
                            scheduler.schedule(() -> handleNewFile(full, isInbox), 1600, TimeUnit.MILLISECONDS);
                        }
                        if (!key.reset()) {
                            keyMap.remove(key);
                            if (keyMap.isEmpty()) break;
                        }
                    }
                } catch (ClosedWatchServiceException | InterruptedException ignored) {
                } catch (Exception e) {
                    System.out.println("[WATCH ERR] " + e.getMessage());
                }
            });
        }

        static boolean shouldIgnoreFile(Path p) {
            String n = p.getFileName().toString().toLowerCase();
            return n.startsWith(".") || n.startsWith("~$") || n.endsWith(".tmp")
                || n.endsWith(".crdownload") || n.endsWith(".part") || n.endsWith(".opdownload");
        }

        static void handleNewFile(Path p, boolean isInbox) {
            try {
                if (!Files.isRegularFile(p)) return;
                String n = p.getFileName().toString().toLowerCase();
                audit("FILE_EVENT", (isInbox ? "INBOX " : "DL ") + p.getFileName());

                if (isInbox && n.endsWith(".java")) {
                    autoCheckJava(p);
                } else if (isInbox && (n.endsWith(".log") || n.endsWith(".err"))) {
                    String txt = trim(Files.readString(p, StandardCharsets.UTF_8), 6000);
                    if (STACK_PAT.matcher(txt).find()) {
                        enqueue("INBOX_LOG", "Read " + p.toAbsolutePath() + ", identify the root error, and give the exact fix.", null, false);
                    }
                } else if (!isInbox && !cliMode && hud != null) {
                    hud.setTempHint("Downloaded: " + trim(p.getFileName().toString(), 18));
                }
            } catch (Exception ignored) {}
        }

        static void autoCheckJava(Path src) {
            Path tmpOut = null;
            try {
                tmpOut = Files.createTempDirectory("jarvis_unified_autocheck_");
                String res = execProcess(new ProcessBuilder("javac", "-d", tmpOut.toString(), src.toAbsolutePath().toString()), 20);
                if (res.startsWith("DONE (exit 0)")) {
                    if (!cliMode && hud != null) hud.setTempHint("OK: " + src.getFileName());
                    audit("AUTO_JAVAC_OK", src.getFileName().toString());
                } else {
                    audit("AUTO_JAVAC_FAIL", src.getFileName().toString());
                    enqueue("AUTO_JAVAC",
                        "File " + src.toAbsolutePath() + " failed javac compilation with:\n" + trim(res, 1500)
                        + "\nExplain the exact bug and provide corrected code.", null, false);
                }
            } catch (Exception ignored) {
            } finally {
                deleteTree(tmpOut);
            }
        }

        static void startMonitorLoops() {
            scheduler.scheduleAtFixedRate(() -> {
                if (!running.get()) return;
                try { checkRoutines(); } catch (Exception ignored) {}
            }, 15, 30, TimeUnit.SECONDS);

            scheduler.scheduleAtFixedRate(() -> {
                if (!running.get() || !clipWatch) return;
                try {
                    String c = readClipSafe();
                    if (c.isBlank() || c.equals(lastClipRaw)) return;
                    lastClipRaw = c;
                    if (c.length() > 30 && !SECRET_PAT.matcher(c).find() && STACK_PAT.matcher(c).find() && !c.equals(lastErrorClip)) {
                        lastErrorClip = c;
                        if (!cliMode && hud != null) hud.setTempHint("Error copied (Ctrl+Alt+Space)");
                        audit("CLIP_ERR_HINT", "Stack trace detected in clipboard");
                    }
                } catch (Exception ignored) {}
            }, 3, 2, TimeUnit.SECONDS);

            scheduler.scheduleAtFixedRate(() -> {
                if (!running.get()) return;
                try { checkSystemHealth(); } catch (Exception ignored) {}
            }, 25, 180, TimeUnit.SECONDS);
        }

        static void checkRoutines() {
            long now = System.currentTimeMillis();
            LocalDate today = LocalDate.now();
            LocalTime nowT = LocalTime.now();
            boolean dirty = false;
            synchronized (routines) {
                for (Routine r : routines) {
                    if (!r.enabled) continue;
                    boolean due = false;
                    try {
                        if ("interval".equals(r.kind)) {
                            long mins = Long.parseLong(r.val);
                            if (mins >= 1 && now - r.lastRun >= mins * 60_000L) due = true;
                        } else if ("daily".equals(r.kind)) {
                            LocalTime target = LocalTime.parse(r.val, HHMM);
                            LocalDate lastDate = r.lastRun == 0 ? null
                                : Instant.ofEpochMilli(r.lastRun).atZone(ZoneId.systemDefault()).toLocalDate();
                            long diffMin = Duration.between(target, nowT).toMinutes();
                            if (!today.equals(lastDate) && diffMin >= 0 && diffMin < 15) due = true;
                        }
                    } catch (Exception ignored) {
                        continue;
                    }
                    if (due) {
                        r.lastRun = now;
                        dirty = true;
                        enqueue("ROUTINE:" + r.id, r.goal, null, false);
                    }
                }
            }
            if (dirty) saveConfig();
        }

        static void checkSystemHealth() {
            try {
                long freeGb = Files.getFileStore(Path.of(".")).getUsableSpace() / (1024L * 1024 * 1024);
                if (freeGb < 3 && canAlert("disk")) {
                    notifyOut("Low Disk Alert", "Sirf " + freeGb + " GB disk space bachi hai.");
                    speak("Warning: disk space sirf " + freeGb + " GB bachi hai.");
                }
                if (!IS_WIN) return;
                String ps = "$os=Get-CimInstance Win32_OperatingSystem;"
                          + "$ram=[math]::Round($os.FreePhysicalMemory/1024);"
                          + "$b=Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue|Select-Object -First 1;"
                          + "if($b){\"RAM=$ram;BAT=$($b.EstimatedChargeRemaining);STAT=$($b.BatteryStatus)\"}else{\"RAM=$ram;BAT=-1;STAT=-1\"}";
                String out = execProcess(new ProcessBuilder("powershell", "-NoProfile", "-Command", ps), 10);
                int ram = parseVal(out, "RAM"), bat = parseVal(out, "BAT"), stat = parseVal(out, "STAT");
                if (ram > 0 && ram < 700 && canAlert("ram")) {
                    notifyOut("Low RAM Alert", "Free RAM sirf " + ram + " MB reh gayi hai.");
                    speak("RAM low ho gayi hai, sirf " + ram + " MB free hai.");
                }
                if (bat >= 0 && bat <= 20 && stat == 1 && canAlert("bat")) {
                    notifyOut("Battery Low", "Battery " + bat + "% hai aur charger unplugged hai.");
                    speak("Battery " + bat + " percent hai, charger laga do.");
                }
            } catch (Exception ignored) {}
        }

        static boolean canAlert(String key) {
            long now = System.currentTimeMillis();
            Long last = alertCooldown.get(key);
            if (last != null && now - last < 30 * 60_000L) return false;
            alertCooldown.put(key, now);
            return true;
        }

        static int parseVal(String s, String key) {
            if (s == null) return -1;
            for (String part : s.trim().split(";")) {
                if (part.startsWith(key + "=")) {
                    try { return Integer.parseInt(part.substring(key.length() + 1).trim()); }
                    catch (NumberFormatException ignored) {}
                }
            }
            return -1;
        }

        static String readClipSafe() {
            if (GraphicsEnvironment.isHeadless()) return "";
            try {
                var cb = Toolkit.getDefaultToolkit().getSystemClipboard();
                if (cb.isDataFlavorAvailable(DataFlavor.stringFlavor)) {
                    Object d = cb.getData(DataFlavor.stringFlavor);
                    return d instanceof String s ? s : "";
                }
            } catch (IllegalStateException | UnsupportedFlavorException | IOException ignored) {}
            return "";
        }

        @SuppressWarnings("unchecked")
        static void loadConfig() {
            if (!Files.exists(AUTO_FILE)) return;
            try {
                Map<String, Object> root = (Map<String, Object>) Json.parse(Files.readString(AUTO_FILE, StandardCharsets.UTF_8));
                if (root.get("autoLevel") instanceof String s) autoLevel = s.equalsIgnoreCase("SAFE") ? "SAFE" : "AUTO";
                if (root.get("clipWatch") instanceof Boolean b) clipWatch = b;
                if (root.get("watchDownloads") instanceof Boolean b) watchDownloads = b;
                if (root.get("continuousVoice") instanceof Boolean b) continuousVoice = b;
                if (root.get("uiAuto") instanceof Boolean b) uiAuto = b;
                synchronized (routines) {
                    routines.clear();
                    int maxId = 0;
                    if (root.get("routines") instanceof List<?> list) {
                        for (Object o : list) {
                            if (!(o instanceof Map<?, ?> m)) continue;
                            String id = String.valueOf(m.get("id"));
                            String kind = String.valueOf(m.get("kind"));
                            String val = String.valueOf(m.get("val"));
                            String goal = String.valueOf(m.get("goal"));
                            long last = m.get("lastRun") instanceof Number n ? n.longValue() : 0L;
                            boolean en = !(m.get("enabled") instanceof Boolean b) || b;
                            routines.add(new Routine(id, kind, val, goal, last, en));
                            if (id.startsWith("r")) {
                                try { maxId = Math.max(maxId, Integer.parseInt(id.substring(1))); } catch (NumberFormatException ignored) {}
                            }
                        }
                    }
                    routineSeq = maxId + 1;
                }
            } catch (Exception e) {
                System.out.println("[AUTO WARN] Config load failed: " + e.getMessage());
            }
        }

        static synchronized void saveConfig() {
            Map<String, Object> root = new LinkedHashMap<>();
            root.put("autoLevel", autoLevel);
            root.put("clipWatch", clipWatch);
            root.put("watchDownloads", watchDownloads);
            root.put("continuousVoice", continuousVoice);
            root.put("uiAuto", uiAuto);
            List<Object> rlist = new ArrayList<>();
            synchronized (routines) {
                for (Routine r : routines) {
                    Map<String, Object> m = new LinkedHashMap<>();
                    m.put("id", r.id);
                    m.put("kind", r.kind);
                    m.put("val", r.val);
                    m.put("goal", r.goal);
                    m.put("lastRun", r.lastRun);
                    m.put("enabled", r.enabled);
                    rlist.add(m);
                }
            }
            root.put("routines", rlist);
            atomicWrite(AUTO_FILE, Json.toJson(root));
        }

        static synchronized void audit(String tag, String msg) {
            try {
                if (Files.exists(AUDIT_FILE) && Files.size(AUDIT_FILE) > 512_000) {
                    Files.move(AUDIT_FILE, Path.of("jarvis_unified_audit.log.bak"), StandardCopyOption.REPLACE_EXISTING);
                }
                String line = LocalDateTime.now().format(STAMP) + " [" + tag + "] " + msg.replace('\n', ' ') + "\n";
                Files.writeString(AUDIT_FILE, line, StandardCharsets.UTF_8, StandardOpenOption.CREATE, StandardOpenOption.APPEND);
            } catch (IOException ignored) {}
        }

        static String readAuditTail(int lines) {
            if (!Files.exists(AUDIT_FILE)) return "Audit log empty hai.";
            try {
                List<String> all = Files.readAllLines(AUDIT_FILE, StandardCharsets.UTF_8);
                int from = Math.max(0, all.size() - lines);
                return String.join("\n", all.subList(from, all.size()));
            } catch (IOException e) {
                return "Audit read error: " + e.getMessage();
            }
        }
    }

    // ---- Multi-Agent Swarm + Persistent Eval Harness ----
    static class Swarm {
        static final Path EVAL_FILE = Path.of("jarvis_unified_evals.json");
        static double bestScore = -1;
        static final List<EvalCase> cases = new ArrayList<>();
        static boolean loaded = false;

        record Task(String role, String brief) {}
        record EvalCase(String id, String type, String prompt, List<String> must, List<String> ban) {}

        static boolean handleCmd(String line, boolean async) {
            String s = line.trim();
            String low = s.toLowerCase();

            if (low.equals("/swarm")) {
                notifyOut("Usage", "/swarm <complex task>\nExample: /swarm design a rate limiter in Java 21 with tests");
                return true;
            }
            if (low.startsWith("/swarm ")) {
                String goal = s.substring(7).trim();
                if (goal.isEmpty()) return true;
                Runnable job = () -> runSwarm(goal);
                if (async) Thread.ofVirtual().start(job);
                else job.run();
                return true;
            }
            if (low.equals("/eval") || low.equals("/eval run")) {
                Runnable job = Swarm::runEval;
                if (async) Thread.ofVirtual().start(job);
                else job.run();
                return true;
            }
            if (low.equals("/eval list")) {
                ensureLoaded();
                notifyOut("Eval Suite", formatCases());
                return true;
            }
            if (low.startsWith("/eval add ") || low.startsWith("/eval java ")) {
                ensureLoaded();
                boolean isJava = low.startsWith("/eval java ");
                String body = s.substring(isJava ? 11 : 10).trim();
                String[] p = body.split("\\|", 2);
                if (p.length < 2 || p[0].isBlank() || p[1].isBlank()) {
                    notifyOut("Usage", "/eval add <prompt>|<kw1,kw2>\nYa Java compile check: /eval java <prompt>|<kw1,kw2>");
                    return true;
                }
                List<String> must = splitKw(p[1]);
                if (must.isEmpty()) {
                    notifyOut("Usage", "Kam se kam 1 keyword do (comma separated).");
                    return true;
                }
                String id = nextId();
                synchronized (cases) {
                    cases.add(new EvalCase(id, isJava ? "java" : "text", p[0].trim(), must, List.of()));
                }
                saveEvals();
                notifyOut("Eval Added", id + " [" + (isJava ? "java" : "text") + "] saved.");
                return true;
            }
            if (low.startsWith("/eval del ")) {
                ensureLoaded();
                String id = s.substring(10).trim();
                boolean ok;
                synchronized (cases) { ok = cases.removeIf(c -> c.id().equalsIgnoreCase(id)); }
                saveEvals();
                notifyOut("Eval Suite", ok ? "Deleted " + id : "Not found: " + id);
                return true;
            }
            if (low.equals("/eval reset-best")) {
                ensureLoaded();
                bestScore = -1;
                saveEvals();
                notifyOut("Eval Suite", "Baseline best score reset ho gaya.");
                return true;
            }
            return false;
        }

        static void runSwarm(String goal) {
            if (!busy.compareAndSet(false, true)) {
                notifyOut("Busy", "Ek task pehle se chal raha hai.");
                return;
            }
            cancelFlag.set(false);
            lastGoal = goal;
            Auto.audit("SWARM_START", trim(goal, 100));
            setState(State.THINKING, "Swarm planning...");

            try {
                String ctx = "LIVE CONTEXT:\n" + Auto.liveContext() + "\n\nMEMORY:\n" + mem.recall(goal);
                List<Task> plan = makePlan(goal, ctx);
                if (cancelFlag.get()) return;

                System.out.println("[SWARM] Running " + plan.size() + " parallel workers...");
                setState(State.ACTING, "Swarm x" + plan.size());

                List<String> notes = runWorkers(goal, ctx, plan);
                if (cancelFlag.get()) return;

                setState(State.THINKING, "Synthesizing...");
                StringBuilder merged = new StringBuilder();
                merged.append("GOAL:\n").append(goal).append("\n\n");
                for (int i = 0; i < plan.size(); i++) {
                    merged.append("=== WORKER ").append(i + 1).append(" [").append(plan.get(i).role()).append("] ===\n")
                          .append(notes.get(i)).append("\n\n");
                }

                String synthSys = "You are Jarvis Swarm Synthesizer. Merge all worker outputs into ONE sharpest, "
                    + "complete, bug-free final answer. Resolve conflicts, remove repetition, and keep code runnable. "
                    + "Match the user's language (Roman Hindi/Hinglish if user wrote that).";

                String draft = llm.callWithFallback(
                    offlineOn ? "LOCAL" : "DEEP",
                    synthSys,
                    List.of(new Msg("user", merged.toString(), null, null)),
                    false
                );

                String javaSrc = extractJava(draft);
                if (javaSrc != null && !cancelFlag.get()) {
                    String compileRes = compileJava(javaSrc);
                    if (!compileRes.equals("OK")) {
                        System.out.println("[SWARM] javac caught error, repairing...");
                        draft = llm.callWithFallback(
                            offlineOn ? "LOCAL" : "CODE",
                            "Fix every javac compile error below and return the corrected complete answer. Keep code inside ```java fences.",
                            List.of(new Msg("user",
                                "GOAL:\n" + goal + "\n\nDRAFT:\n" + draft + "\n\nJAVAC ERRORS:\n" + trim(compileRes, 1800),
                                null, null)),
                            false
                        );
                    } else {
                        System.out.println("[SWARM] javac check PASSED.");
                    }
                }

                if (criticOn && !cancelFlag.get()) {
                    String verdict = llm.callWithFallback(
                        offlineOn ? "LOCAL" : "DEEP",
                        "Strict reviewer. Reply EXACTLY 'PASS' if accurate, complete, and solves GOAL; else 'FAIL: <exact issue>'.",
                        List.of(new Msg("user", "GOAL:\n" + goal + "\n\nANSWER:\n" + draft, null, null)),
                        false
                    );
                    if (verdict != null && !verdict.trim().toUpperCase().startsWith("PASS")) {
                        System.out.println("[SWARM] Critic fix: " + trim(verdict, 120));
                        draft = llm.callWithFallback(
                            offlineOn ? "LOCAL" : "DEEP",
                            "Fix every issue listed by Critic and return ONLY the improved final answer.",
                            List.of(new Msg("user", "GOAL:\n" + goal + "\n\nDRAFT:\n" + draft + "\n\nCRITIC:\n" + verdict, null, null)),
                            false
                        );
                        mem.addLesson("Swarm caught gap on: " + trim(goal, 60));
                    }
                }

                Auto.audit("SWARM_DONE", "workers=" + plan.size() + " | " + trim(goal, 80));
                deliverFinal("Jarvis Swarm", draft, trim(draft.replaceAll("\\s+", " "), 170));
            } catch (Exception e) {
                setState(State.ERROR, "Swarm error");
                notifyOut("Swarm Error", String.valueOf(e.getMessage()));
                resetIdleLater();
            } finally {
                busy.set(false);
                cancelFlag.set(false);
                if (!speaking) setState(State.IDLE, "");
            }
        }

        static List<Task> makePlan(String goal, String ctx) {
            String sys = "You are Jarvis Swarm Planner. Split the user goal into 2 to 4 distinct specialist subtasks. "
                + "Reply ONLY with JSON: {\"tasks\":[{\"role\":\"ARCHITECT|CODER|DEBUGGER|RESEARCHER|CRITIC\",\"brief\":\"specific subtask\"}]}";
            try {
                String raw = llm.callWithFallback(
                    offlineOn ? "LOCAL" : "FAST",
                    sys,
                    List.of(new Msg("user", "GOAL:\n" + goal + "\n\n" + ctx, null, null)),
                    true
                );
                Map<String, Object> obj = extractJson(raw);
                if (obj != null && obj.get("tasks") instanceof List<?> list) {
                    List<Task> out = new ArrayList<>();
                    for (Object item : list) {
                        if (item instanceof Map<?, ?> m) {
                            String role = asStr(m.get("role")).toUpperCase();
                            String brief = asStr(m.get("brief"));
                            if (!brief.isEmpty()) out.add(new Task(role.isEmpty() ? "ARCHITECT" : role, brief));
                        }
                        if (out.size() >= 4) break;
                    }
                    if (out.size() >= 2) return out;
                }
            } catch (Exception e) {
                System.out.println("[SWARM] Planner fallback: " + e.getMessage());
            }
            return List.of(
                new Task("ARCHITECT", "Break down architecture, constraints, and edge cases for: " + goal),
                new Task("CODER", "Provide the cleanest practical implementation and spot traps for: " + goal)
            );
        }

        static List<String> runWorkers(String goal, String ctx, List<Task> plan) {
            List<String> out = new ArrayList<>(Collections.nCopies(plan.size(), ""));
            try (var ex = Executors.newVirtualThreadPerTaskExecutor()) {
                List<Future<String>> futs = new ArrayList<>();
                for (Task t : plan) {
                    String mode = offlineOn ? "LOCAL" : switch (t.role()) {
                        case "CODER", "DEBUGGER" -> "CODE";
                        case "RESEARCHER" -> "FAST";
                        default -> "DEEP";
                    };
                    String sys = "You are Jarvis " + t.role() + " worker. Be dense, accurate, and concrete. No fluff.\n" + ctx;
                    String prompt = "MAIN GOAL:\n" + goal + "\n\nYOUR SUBTASK:\n" + t.brief();
                    futs.add(ex.submit(() -> llm.callWithFallback(
                        mode, sys, List.of(new Msg("user", prompt, null, null)), false
                    )));
                }
                for (int i = 0; i < futs.size(); i++) {
                    try {
                        out.set(i, trim(futs.get(i).get(75, TimeUnit.SECONDS), 3200));
                    } catch (Exception e) {
                        out.set(i, "[WORKER_FAILED: " + e.getMessage() + "]");
                    }
                }
            }
            return out;
        }

        static void runEval() {
            ensureLoaded();
            if (!busy.compareAndSet(false, true)) {
                notifyOut("Busy", "Eval chalane ke liye pehle active task khatam hone do.");
                return;
            }
            cancelFlag.set(false);
            setState(State.THINKING, "Running evals...");

            List<EvalCase> snap;
            synchronized (cases) { snap = new ArrayList<>(cases); }
            if (snap.isEmpty()) {
                busy.set(false);
                setState(State.IDLE, "");
                notifyOut("Eval Suite", "Koi eval case nahi hai. /eval add se jodo.");
                return;
            }

            int passed = 0;
            int ranCount = 0;
            long totalMs = 0;
            StringBuilder report = new StringBuilder();

            try {
                for (int i = 0; i < snap.size(); i++) {
                    if (cancelFlag.get()) {
                        report.append("Cancelled mid-run.\n");
                        break;
                    }
                    EvalCase c = snap.get(i);
                    setState(State.ACTING, "Eval " + (i + 1) + "/" + snap.size());
                    long t0 = System.currentTimeMillis();
                    String ans;
                    try {
                        String mode = offlineOn ? "LOCAL" : (c.type().equals("java") ? "CODE" : "DEEP");
                        String sys = c.type().equals("java")
                            ? "Return accurate, complete Java 21 code inside a single ```java fenced block. Concise explanation only if needed."
                            : "Be direct, accurate, and concise. Answer all constraints strictly.";
                        ans = llm.callWithFallback(mode, sys, List.of(new Msg("user", c.prompt(), null, null)), false);
                    } catch (Exception e) {
                        report.append("[").append(c.id()).append("] FAIL (LLM error: ").append(e.getMessage()).append(")\n");
                        if (i == 0) {
                            report.append("Aborted early — API key/model config check karo.\n");
                            break;
                        }
                        continue;
                    }
                    long ms = System.currentTimeMillis() - t0;
                    totalMs += ms;
                    ranCount++;

                    List<String> misses = new ArrayList<>();
                    String low = ans.toLowerCase();
                    for (String kw : c.must()) {
                        if (!low.contains(kw.toLowerCase())) misses.add("missing:" + kw);
                    }
                    for (String bad : c.ban()) {
                        if (low.contains(bad.toLowerCase())) misses.add("banned:" + bad);
                    }
                    if (c.type().equals("java")) {
                        String src = extractJava(ans);
                        if (src == null) misses.add("no_java_block");
                        else if (!compileJava(src).equals("OK")) misses.add("javac_fail");
                    }

                    if (misses.isEmpty()) {
                        passed++;
                        report.append("[").append(c.id()).append("] PASS (").append(ms).append(" ms)\n");
                    } else {
                        report.append("[").append(c.id()).append("] FAIL (").append(ms).append(" ms) -> ")
                              .append(String.join(", ", misses)).append("\n");
                    }
                }

                double pct = Math.round((passed * 1000.0) / snap.size()) / 10.0;
                long avgMs = ranCount == 0 ? 0 : totalMs / ranCount;
                String delta;
                if (bestScore < 0) {
                    bestScore = pct;
                    saveEvals();
                    delta = "Baseline saved!";
                } else if (pct > bestScore) {
                    delta = "NEW BEST (+" + Math.round((pct - bestScore) * 10.0) / 10.0 + "% vs " + bestScore + "%)";
                    bestScore = pct;
                    saveEvals();
                } else if (pct < bestScore) {
                    delta = "REGRESSION (" + Math.round((pct - bestScore) * 10.0) / 10.0 + "% vs best " + bestScore + "%)";
                } else {
                    delta = "Tied best (" + bestScore + "%)";
                }

                String summary = "Score: " + passed + "/" + snap.size() + " (" + pct + "%) | Avg: " + avgMs + " ms\n"
                    + delta + "\n\n" + report.toString().trim();
                Auto.audit("EVAL", passed + "/" + snap.size() + " (" + pct + "%) | " + delta);
                deliverFinal("Jarvis Eval Report", summary, "Eval score " + passed + " out of " + snap.size() + ".");
            } finally {
                busy.set(false);
                cancelFlag.set(false);
                if (!speaking) setState(State.IDLE, "");
            }
        }

        static String extractJava(String text) {
            if (text == null) return null;
            Matcher m = CODE_FENCE.matcher(text);
            while (m.find()) {
                String body = m.group(1).strip();
                if (body.contains("class ") || body.contains("record ") || body.contains("interface ") || body.contains("enum ")) {
                    return body;
                }
            }
            return null;
        }

        static String compileJava(String code) {
            Path tmp = null;
            try {
                tmp = Files.createTempDirectory("jarvis_unified_eval_");
                Matcher m = PUB_TYPE.matcher(code);
                String cls = m.find() ? m.group(1) : "JarvisEval";
                Path src = tmp.resolve(cls + ".java");
                Files.writeString(src, code, StandardCharsets.UTF_8);
                String res = execProcess(new ProcessBuilder("javac", "-d", tmp.toString(), src.toAbsolutePath().toString()), 20);
                return res.startsWith("DONE (exit 0)") ? "OK" : res;
            } catch (Exception e) {
                return "javac error: " + e.getMessage();
            } finally {
                deleteTree(tmp);
            }
        }

        @SuppressWarnings("unchecked")
        static synchronized void ensureLoaded() {
            if (loaded) return;
            loaded = true;
            if (Files.exists(EVAL_FILE)) {
                try {
                    Map<String, Object> root = (Map<String, Object>) Json.parse(Files.readString(EVAL_FILE, StandardCharsets.UTF_8));
                    if (root.get("bestScore") instanceof Number n) bestScore = n.doubleValue();
                    if (root.get("cases") instanceof List<?> list) {
                        for (Object o : list) {
                            if (!(o instanceof Map<?, ?> m)) continue;
                            String id = asStr(m.get("id"));
                            String type = asStr(m.get("type"));
                            String prompt = asStr(m.get("prompt"));
                            List<String> must = toStrList(m.get("must"));
                            List<String> ban = toStrList(m.get("ban"));
                            if (!prompt.isEmpty()) cases.add(new EvalCase(id, type.isEmpty() ? "text" : type, prompt, must, ban));
                        }
                    }
                    return;
                } catch (Exception e) {
                    System.out.println("[EVAL WARN] Corrupt eval file, recreating defaults: " + e.getMessage());
                }
            }
            cases.add(new EvalCase(
                "e1", "java",
                "Write a thread-safe Java 21 class SafeCounter with increment() and get() using AtomicInteger.",
                List.of("AtomicInteger", "increment"), List.of()
            ));
            cases.add(new EvalCase(
                "e2", "text",
                "In Java, if thread A is inside a synchronized method on obj, what Thread.State is thread B in when trying to call another synchronized method on the same obj? Reply with the exact state name.",
                List.of("BLOCKED"), List.of()
            ));
            cases.add(new EvalCase(
                "e3", "text",
                "List exactly two reasons why a desktop AI assistant should ask confirmation before running 'rm -rf' or 'format'.",
                List.of("data"), List.of()
            ));
            saveEvals();
        }

        static synchronized void saveEvals() {
            Map<String, Object> root = new LinkedHashMap<>();
            root.put("bestScore", bestScore);
            List<Object> arr = new ArrayList<>();
            for (EvalCase c : cases) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("id", c.id());
                m.put("type", c.type());
                m.put("prompt", c.prompt());
                m.put("must", c.must());
                m.put("ban", c.ban());
                arr.add(m);
            }
            root.put("cases", arr);
            atomicWrite(EVAL_FILE, Json.toJson(root));
        }

        static List<String> toStrList(Object o) {
            List<String> out = new ArrayList<>();
            if (o instanceof List<?> l) {
                for (Object x : l) {
                    String s = asStr(x);
                    if (!s.isEmpty()) out.add(s);
                }
            }
            return out;
        }

        static List<String> splitKw(String raw) {
            List<String> out = new ArrayList<>();
            for (String s : raw.split(",")) {
                String t = s.trim();
                if (!t.isEmpty()) out.add(t);
            }
            return out;
        }

        static String nextId() {
            int max = 0;
            synchronized (cases) {
                for (EvalCase c : cases) {
                    if (c.id().startsWith("e")) {
                        try { max = Math.max(max, Integer.parseInt(c.id().substring(1))); }
                        catch (NumberFormatException ignored) {}
                    }
                }
            }
            return "e" + (max + 1);
        }

        static String formatCases() {
            StringBuilder sb = new StringBuilder();
            sb.append("Best score: ").append(bestScore < 0 ? "(none yet)" : bestScore + "%").append("\n\n");
            synchronized (cases) {
                if (cases.isEmpty()) return sb.append("(empty)").toString();
                for (EvalCase c : cases) {
                    sb.append("- ").append(c.id()).append(" [").append(c.type()).append("] ")
                      .append(trim(c.prompt(), 85))
                      .append(" (must: ").append(String.join(", ", c.must())).append(")\n");
                }
            }
            return sb.toString().trim();
        }
    }

    // ---- Glowing Blue Particle-Ring HUD (Zero-Dep Swing / Java2D) ----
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
            try { win.setBackground(new Color(0, 0, 0, 0)); } catch (Exception ignored) {}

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
                        if (dragged) mem.setUiPos(win.getX(), win.getY());
                        else if (e.getClickCount() >= 2) {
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
            cmdField = new JTextField(26);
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
            resTitle = new JLabel("Jarvis");
            resTitle.setForeground(new Color(0, 215, 255));
            resTitle.setFont(new Font("Segoe UI", Font.BOLD, 12));
            JPanel btns = new JPanel(new FlowLayout(FlowLayout.RIGHT, 6, 0));
            btns.setOpaque(false);
            JButton copyBtn = miniBtn("Copy");
            JButton closeBtn = miniBtn("×");
            closeBtn.addActionListener(e -> resCard.setVisible(false));
            btns.add(copyBtn);
            btns.add(closeBtn);
            top.add(resTitle, BorderLayout.WEST);
            top.add(btns, BorderLayout.EAST);

            resArea = new JTextArea(12, 46);
            resArea.setEditable(false);
            resArea.setLineWrap(true);
            resArea.setWrapStyleWord(true);

            copyBtn.addActionListener(e -> {
                setClip(resArea.getText());
                copyBtn.setText("Copied!");
                Timer t = new Timer(1200, ev -> copyBtn.setText("Copy"));
                t.setRepeats(false);
                t.start();
            });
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
            addItem(m, "Voice Listen / Send (Ctrl+Alt+Space)", JarvisUnifiedBrain::startVoiceToggle);
            addItem(m, "Command Bar (Ctrl+Alt+O)", this::showCmdBar);
            addItem(m, "Run Eval Benchmark (/eval)", () -> submitInput("/eval", true));
            m.addSeparator();
            addItem(m, "Mode: AUTO", () -> handleCmd("/mode auto"));
            addItem(m, "Mode: CODE", () -> handleCmd("/mode code"));
            addItem(m, "Mode: DEEP", () -> handleCmd("/mode deep"));
            addItem(m, "Mode: LOCAL", () -> handleCmd("/mode local"));
            m.addSeparator();
            addItem(m, "Toggle Continuous Voice Loop", () -> Auto.handleCmd("/auto loop " + (Auto.continuousVoice ? "off" : "on")));
            addItem(m, "Toggle Auto Level (AUTO/SAFE)", () -> Auto.handleCmd("/auto level " + (Auto.autoLevel.equals("AUTO") ? "safe" : "auto")));
            addItem(m, "Toggle Voice Output", () -> handleCmd("/voice " + (voiceOn ? "off" : "on")));
            addItem(m, "Toggle Critic Loop", () -> handleCmd("/critic " + (criticOn ? "off" : "on")));
            addItem(m, "Toggle Offline Mode", () -> handleCmd("/offline " + (offlineOn ? "off" : "on")));
            m.addSeparator();
            addItem(m, "Automation Status", () -> Auto.handleCmd("/auto status"));
            addItem(m, "Audit Log", () -> Auto.handleCmd("/auto audit"));
            addItem(m, "View Memory", () -> handleCmd("/mem"));
            addItem(m, "View Skills", () -> handleCmd("/skills"));
            addItem(m, "View Reminders", () -> handleCmd("/reminders"));
            addItem(m, "Stop Current Task (Ctrl+Alt+S)", () -> submitInput("/stop", false));
            m.addSeparator();
            addItem(m, "Exit Jarvis", () -> Auto.handleCmd("/exit"));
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
                MenuItem exit = new MenuItem("Exit Jarvis");
                exit.addActionListener(e -> Auto.handleCmd("/exit"));
                pm.add(open);
                pm.add(toggle);
                pm.addSeparator();
                pm.add(exit);

                TrayIcon ti = new TrayIcon(ico, "Jarvis Brain", pm);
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

                float glowR = (float) (54 + pulse * (state == State.IDLE ? 2 : 5));
                RadialGradientPaint aura = new RadialGradientPaint(
                    new Point2D.Double(cx, cy), Math.max(1f, glowR),
                    new float[]{0f, 0.65f, 1f},
                    new Color[]{new Color(rgb[0], rgb[1], rgb[2], 70), new Color(rgb[0], rgb[1], rgb[2], 32), new Color(rgb[0], rgb[1], rgb[2], 0)}
                );
                g.setPaint(aura);
                g.fill(new Ellipse2D.Double(cx - glowR, cy - glowR, glowR * 2, glowR * 2));

                double coreR = 39;
                RadialGradientPaint core = new RadialGradientPaint(
                    new Point2D.Double(cx, cy), (float) coreR,
                    new float[]{0f, 0.8f, 1f},
                    new Color[]{new Color(4, 16, 34, 215), new Color(2, 10, 24, 230), new Color(rgb[0], rgb[1], rgb[2], 95)}
                );
                g.setPaint(core);
                g.fill(new Ellipse2D.Double(cx - coreR, cy - coreR, coreR * 2, coreR * 2));

                g.setStroke(new BasicStroke(2.6f));
                g.setColor(new Color(rgb[0], rgb[1], rgb[2], 235));
                g.draw(new Ellipse2D.Double(cx - 38, cy - 38, 76, 76));

                double deg = Math.toDegrees(phase) % 360;
                g.setStroke(new BasicStroke(1.8f, BasicStroke.CAP_ROUND, BasicStroke.JOIN_ROUND));
                g.setColor(new Color(rgb[0], rgb[1], rgb[2], 190));
                g.draw(new Arc2D.Double(cx - 31, cy - 31, 62, 62, deg, 105, Arc2D.OPEN));
                g.draw(new Arc2D.Double(cx - 31, cy - 31, 62, 62, deg + 180, 95, Arc2D.OPEN));

                g.setStroke(new BasicStroke(1.2f, BasicStroke.CAP_ROUND, BasicStroke.JOIN_ROUND));
                g.setColor(new Color(180, 245, 255, 160));
                g.draw(new Arc2D.Double(cx - 24, cy - 24, 48, 48, -deg * 1.4, 70, Arc2D.OPEN));
                g.draw(new Arc2D.Double(cx - 24, cy - 24, 48, 48, -deg * 1.4 + 180, 70, Arc2D.OPEN));

                for (int i = 0; i < 16; i++) {
                    double a = phase * 0.55 + i * (Math.PI * 2 / 16);
                    double pr = 44.5 + Math.sin(phase * 1.8 + i) * 1.6;
                    double px = cx + Math.cos(a) * pr;
                    double py = cy + Math.sin(a) * pr;
                    int alpha = 95 + (int) ((Math.sin(phase * 2 + i * 0.9) + 1) * 70);
                    g.setColor(new Color(rgb[0], rgb[1], rgb[2], Math.min(255, alpha)));
                    g.fill(new Ellipse2D.Double(px - 1.3, py - 1.3, 2.6, 2.6));
                }

                double dotR = 7 + (state == State.IDLE ? pulse * 1.0 : pulse * 2.6);
                g.setColor(new Color(rgb[0], rgb[1], rgb[2], 220));
                g.fill(new Ellipse2D.Double(cx - dotR, cy - dotR, dotR * 2, dotR * 2));
                g.setColor(new Color(230, 252, 255, 230));
                g.fill(new Ellipse2D.Double(cx - 3.2, cy - 3.2, 6.4, 6.4));

                String activeLabel = !hint.isEmpty() ? hint
                    : (System.currentTimeMillis() < tempHintUntil ? tempHint : "");
                if (!activeLabel.isEmpty()) {
                    String shortLbl = trim(activeLabel, 22);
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
        final String style = env("JARVIS_API_STYLE", "gemini").toLowerCase();
        final String apiKey = env("GEMINI_API_KEY", env("JARVIS_API_KEY", ""));
        final String baseModel = env("JARVIS_FAST_MODEL", env("JARVIS_MODEL", ""));
        final String geminiBase = stripTrailingSlash(env("JARVIS_GEMINI_BASE", "https://generativelanguage.googleapis.com/v1beta/models"));
        final String openaiUrl = env("JARVIS_BASE_URL", "https://openrouter.ai/api/v1/chat/completions");
        final String localUrl = env("JARVIS_LOCAL_URL", "http://localhost:11434/v1/chat/completions");

        String modelFor(String mode) {
            String raw = switch (mode) {
                case "LOCAL" -> env("JARVIS_LOCAL_MODEL", "");
                case "VISION" -> env("JARVIS_VISION_MODEL", baseModel);
                case "DEEP" -> env("JARVIS_DEEP_MODEL", env("JARVIS_CODE_MODEL", baseModel));
                case "CODE" -> env("JARVIS_CODE_MODEL", baseModel);
                default -> baseModel;
            };
            return raw.startsWith("models/") ? raw.substring(7) : raw;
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
            if (offlineOn) {
                throw new IllegalStateException("Offline mode ON hai par JARVIS_LOCAL_MODEL set nahi hai.");
            }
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

        static String stripTrailingSlash(String s) {
            return s.endsWith("/") ? s.substring(0, s.length() - 1) : s;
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
                try { Files.move(MEM_FILE, Path.of("jarvis_unified_mem.json.bak"), StandardCopyOption.REPLACE_EXISTING); } catch (IOException ignored) {}
            }
        }

        synchronized void save() {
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
            atomicWrite(MEM_FILE, Json.toJson(root));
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
