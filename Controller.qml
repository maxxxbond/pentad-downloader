pragma ComponentBehavior: Bound
import QtQuick
import QtQml
import Quickshell.Io
import "logic/jobs.mjs" as Jobs

// The download queue of one placement. It runs helper/pentad_download.py for one link at a time, folds
// its JSON events into `state` (logic/jobs.mjs) and starts the next link when one finishes. The view
// reads `state` and `summary` and calls the functions below. The queue lives while Pentad runs, so a
// download keeps going when the left menu closes.
QtObject {
    id: root
    required property string instanceId
    required property var settings
    required property var services

    readonly property string helperPath: decodeURIComponent(Qt.resolvedUrl('helper/pentad_download.py').toString().replace(/^file:\/\//, ''))
    readonly property bool allowed: !services.preview && !services.safeMode
    property var state: Jobs.initialState
    readonly property var summary: Jobs.summary(state)
    property string runningId: ''
    property bool cancelling: false
    property var pendingProgress: null

    // Returns a receipt; rejected batches keep their input and do not start a job.
    function add(text, mode) {
        if (!allowed) return { added: 0, reason: 'disabled' };
        if (typeof text !== 'string' || text.length > Jobs.MAX_INPUT) return { added: 0, reason: 'too-large' };
        const links = Jobs.linksIn(text, Jobs.MAX_LINKS + 1);
        if (!links.length) return { added: 0, reason: 'empty' };
        const result = Jobs.planAddition(state, links, mode);
        if (result.added) {
            state = result.state;
            pump();
        }
        return { added: result.added, reason: result.reason };
    }
    function cancel(id) {
        if (id === runningId && worker.running) {
            flushProgress(false);
            cancelling = true;
            worker.signal(15);
        } else {
            state = Jobs.cancelQueued(state, id);
        }
    }
    function retry(id) {
        if (!allowed) return false;
        const next = Jobs.retry(state, id);
        if (next === state) return false;
        state = next;
        pump();
        return true;
    }
    function remove(id) { state = Jobs.remove(state, id); }
    function clearFinished() { state = Jobs.clearFinished(state); }

    function pump() {
        if (!allowed || worker.running || runningId !== '') return;
        const job = Jobs.nextJob(state);
        if (!job) return;
        progressTimer.stop();
        pendingProgress = null;
        runningId = job.id;
        cancelling = false;
        state = Jobs.start(state, job.id);
        worker.command = Jobs.command(helperPath, job, settings);
        worker.running = true;
    }

    function applyEvent(id, event) {
        const before = state;
        const next = Jobs.reduce(before, id, event);
        if (next !== before) state = next;
    }

    // First progress is immediate. Later samples replace one bounded slot until
    // the non-restarting timer fires. Every other event flushes that slot first.
    function flushProgress(keepWindow) {
        const pending = pendingProgress;
        pendingProgress = null;
        progressTimer.stop();
        if (pending && pending.id === runningId) {
            applyEvent(pending.id, pending.event);
            if (keepWindow) progressTimer.start();
        }
    }
    function handleEvent(event) {
        if (!runningId || !event || typeof event.event !== 'string') return;
        if (event.event === 'progress') {
            if (progressTimer.running) {
                pendingProgress = { id: runningId, event: Object.assign({ event: 'progress' }, Jobs.progressFields(event)) };
            } else {
                applyEvent(runningId, event);
                progressTimer.start();
            }
        } else {
            flushProgress(false);
            applyEvent(runningId, event);
        }
    }
    readonly property Timer progressTimer: Timer {
        interval: 100
        repeat: false
        onTriggered: root.flushProgress(true)
    }

    readonly property Process worker: Process {
        stdout: SplitParser {
            splitMarker: '\n'
            onRead: function (line) {
                let event = null;
                try { event = JSON.parse(String(line)); } catch (error) { return; }
                root.handleEvent(event);
            }
        }
        onExited: function (exitCode, exitStatus) {
            root.flushProgress(false);
            const id = root.runningId;
            root.runningId = '';
            if (id) root.state = Jobs.stopped(root.state, id, root.cancelling);
            root.cancelling = false;
            Qt.callLater(root.pump);
        }
    }

    // Spotlight and its "dl" keyword run the helper on their own; they read these settings from a file.
    readonly property string settingsJson: JSON.stringify({
        folder: String(settings.folder || ''), quality: String(settings.quality || '1080'),
        compatible: settings.compatible !== false, browser: String(settings.browser || 'auto'),
        playlists: settings.playlists === true, folderPerSite: settings.folderPerSite === true
    })
    readonly property Process saver: Process {
        command: ['python3', '-I', root.helperPath, 'save-settings', root.settingsJson]
    }
    onSettingsJsonChanged: if (allowed) saver.running = true
    Component.onCompleted: if (allowed) saver.running = true
    Component.onDestruction: if (worker.running) worker.signal(15)
}
