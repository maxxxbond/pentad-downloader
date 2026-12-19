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

    // Adds every link found in `text`; returns how many were added.
    function add(text, mode) {
        const links = Jobs.linksIn(text);
        if (!links.length || !allowed) return 0;
        const before = state.jobs.length;
        state = Jobs.addJobs(state, links, mode);
        pump();
        return Math.max(0, state.jobs.length - before);
    }
    function cancel(id) {
        if (id === runningId && worker.running) {
            cancelling = true;
            worker.signal(15);
        } else {
            state = Jobs.cancelQueued(state, id);
        }
    }
    function retry(id) { state = Jobs.retry(state, id); pump(); }
    function remove(id) { state = Jobs.remove(state, id); }
    function clearFinished() { state = Jobs.clearFinished(state); }

    function pump() {
        if (!allowed || worker.running || runningId !== '') return;
        const job = Jobs.nextJob(state);
        if (!job) return;
        runningId = job.id;
        cancelling = false;
        state = Jobs.start(state, job.id);
        worker.command = Jobs.command(helperPath, job, settings);
        worker.running = true;
    }

    readonly property Process worker: Process {
        stdout: SplitParser {
            splitMarker: '\n'
            onRead: function (line) {
                let event = null;
                try { event = JSON.parse(String(line)); } catch (error) { return; }
                if (root.runningId) root.state = Jobs.reduce(root.state, root.runningId, event);
            }
        }
        onExited: function (exitCode, exitStatus) {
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
