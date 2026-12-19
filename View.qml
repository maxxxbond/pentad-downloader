pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.components
import qs.theme
import "logic/jobs.mjs" as Jobs

// The Download tool in the left menu: paste or drop links, pick video or sound, press Download. The
// queue under it shows each link's progress, then opens the file or its folder. The work runs in the
// controller (Controller.qml), so it goes on when the menu closes.
Item {
    id: root
    required property string instanceId
    required property var context
    required property var settings
    required property var services
    required property var controller

    readonly property string toolId: "maxxxbond.downloader"
    property bool canAppendInput: true
    property string mode: "auto"
    property string message: ""
    readonly property bool preview: services.preview || (!!context && context.preview === true)
    readonly property var jobs: controller ? controller.state.jobs : []
    readonly property var summary: controller ? controller.summary : ({ active: 0, percent: null, finished: false })

    function t(source, args) { return services.text(source, args) }
    function icon(name) { return Qt.resolvedUrl("icons/" + name + ".svg") }
    function fileUrl(path) { return "file://" + String(path).split("/").map(encodeURIComponent).join("/") }

    function acceptInput(items, choice) {
        if (!Array.isArray(items) || !items.length) return false
        if (["", "replace", "append"].indexOf(choice) < 0) return false
        if (links.text.trim() && !choice) return false
        const incoming = items.map(item => item && (typeof item.value === "string" ? item.value : item.uri || "")).join("\n")
        if (!Jobs.linksIn(incoming).length) return false
        const next = choice === "append" && links.text.trim() ? links.text.trim() + "\n" + incoming : incoming
        if (next.length > 65536) return false
        links.text = next
        message = ""
        return true
    }

    function paste() {
        clipboard.text = ""
        clipboard.paste()
        const found = Jobs.linksIn(clipboard.text)
        clipboard.text = ""
        if (!found.length) {
            message = t("The clipboard has no link.")
            return false
        }
        links.text = links.text.trim() ? links.text.trim() + "\n" + found.join("\n") : found.join("\n")
        message = ""
        return true
    }

    function start() {
        if (preview || !controller) return
        if (!Jobs.linksIn(links.text).length && !paste()) {
            message = t("Paste a link first.")
            return
        }
        const added = controller.add(links.text, mode)
        if (added > 0) {
            links.text = ""
            message = ""
        } else {
            message = services.safeMode ? t("Downloads are off in safe mode.") : t("These links are already downloading.")
        }
    }

    function openFolder() {
        const done = root.jobs.find(job => job.status === "done" && job.folder)
        if (done) {
            Qt.openUrlExternally(fileUrl(done.folder))
            return
        }
        const home = String(Quickshell.env("HOME") || "")
        const configured = String(settings.folder || "").trim().replace(/^~(?=\/|$)/, home)
        Qt.openUrlExternally(fileUrl(configured || home + "/Downloads"))
    }

    implicitWidth: 330
    implicitHeight: content.implicitHeight

    TextEdit {
        id: clipboard
        visible: false
    }

    Column {
        id: content
        width: root.width
        spacing: Metrics.space3

        PentadTextArea {
            id: links
            objectName: "downloader-links"
            width: parent.width
            placeholderText: root.t("Links to download: video, music, pictures, files")
            Component.onCompleted: text = root.services.toolWorkspace.draftFor(root.toolId)
            onTextChanged: root.services.toolWorkspace.setDraft(root.toolId, text)
        }

        PentadSegmented {
            objectName: "downloader-mode"
            width: parent.width
            fill: Theme.tokens.surfaceRaised
            accessibleName: root.t("What to save")
            options: [
                { value: "auto", label: root.t("Everything"), icon: root.icon("videocam"), description: root.t("Video, pictures or the file, whatever the link has") },
                { value: "audio", label: root.t("Sound only"), icon: root.icon("music-note"), description: root.t("The sound as an MP3") }
            ]
            value: root.mode
            onActivated: function (value) { root.mode = value }
        }

        PentadText {
            objectName: "downloader-message"
            visible: root.message !== ""
            width: parent.width
            text: root.message
            textFormat: Text.PlainText
            role: "caption"
            color: Theme.tokens.error
            wrapMode: Text.Wrap
        }

        PentadActionBar {
            objectName: "downloader-actions"
            width: parent.width
            primaryText: root.t("Download", { context: "button" })
            primaryEnabled: !root.preview && !!root.controller
            actions: [
                { id: "paste", symbol: "phone/content-paste-go", name: root.t("Paste link") },
                { id: "folder", symbol: "tools/folder-open", name: root.t("Open the download folder") }
            ]
            onPrimaryClicked: root.start()
            onActivated: function (id) {
                if (id === "paste") root.paste()
                else if (id === "folder") root.openFolder()
            }
        }

        // The queue: newest first.
        Column {
            width: parent.width
            visible: root.jobs.length > 0
            spacing: 0

            Item {
                width: parent.width
                implicitHeight: Metrics.controlSmall
                PentadText {
                    anchors.left: parent.left
                    anchors.verticalCenter: parent.verticalCenter
                    text: root.summary.active > 0
                        ? root.services.plural(root.summary.active, "{count} downloading", "{count} downloading")
                        : root.t("Downloads")
                    textFormat: Text.PlainText
                    role: "caption"
                    color: Theme.tokens.textMuted
                }
                PentadButton {
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    visible: root.summary.finished
                    variant: "quiet"
                    controlHeight: Metrics.controlSmall
                    text: root.t("Clear")
                    accessibleName: root.t("Clear finished downloads")
                    onClicked: if (root.controller) root.controller.clearFinished()
                }
            }

            Repeater {
                model: root.jobs
                delegate: PentadListRow {
                    id: row
                    required property var modelData
                    readonly property var shown: Jobs.describe(modelData, (source, args) => root.services.text(source, args),
                        (count, one, other, args) => root.services.plural(count, one, other, args))
                    readonly property bool running: modelData.status === "running"
                    readonly property bool waiting: modelData.status === "queued"
                    readonly property bool done: modelData.status === "done"
                    readonly property bool failed: modelData.status === "failed" || modelData.status === "cancelled"
                    width: parent.width
                    leftPadding: 0
                    rightPadding: 0
                    iconSource: root.icon(shown.icon)
                    iconColor: shown.tone === "error" ? Theme.tokens.error : shown.tone === "done" ? Theme.tokens.accent : Theme.tokens.textMuted
                    title: shown.title
                    subtitle: shown.subtitle
                    onActivated: {
                        if (done && modelData.files.length === 1) Qt.openUrlExternally(root.fileUrl(modelData.files[0]))
                        else if (done && modelData.folder) Qt.openUrlExternally(root.fileUrl(modelData.folder))
                        else if (failed && root.controller) root.controller.retry(modelData.id)
                    }

                    PentadProgressRing {
                        visible: row.running
                        width: Metrics.statusIcon
                        height: Metrics.statusIcon
                        progress: row.modelData.percent === null ? -1 : row.modelData.percent / 100
                        shine: true
                    }
                    PentadButton {
                        visible: row.done && !!row.modelData.folder
                        width: Metrics.controlSmall
                        controlHeight: Metrics.controlSmall
                        variant: "quiet"
                        iconSource: root.icon("folder-open")
                        accessibleName: root.t("Show in folder")
                        onClicked: Qt.openUrlExternally(root.fileUrl(row.modelData.folder))
                        PentadToolTip { visible: parent.hovered; text: parent.accessibleName }
                    }
                    PentadButton {
                        visible: row.failed
                        width: Metrics.controlSmall
                        controlHeight: Metrics.controlSmall
                        variant: "quiet"
                        iconSource: root.icon("restart")
                        accessibleName: root.t("Try again")
                        onClicked: if (root.controller) root.controller.retry(row.modelData.id)
                        PentadToolTip { visible: parent.hovered; text: parent.accessibleName }
                    }
                    PentadButton {
                        width: Metrics.controlSmall
                        controlHeight: Metrics.controlSmall
                        variant: "quiet"
                        iconSource: root.icon("close")
                        accessibleName: row.running || row.waiting ? root.t("Stop") : root.t("Remove from the list")
                        onClicked: {
                            if (!root.controller) return
                            if (row.running || row.waiting) root.controller.cancel(row.modelData.id)
                            else root.controller.remove(row.modelData.id)
                        }
                        PentadToolTip { visible: parent.hovered; text: parent.accessibleName }
                    }
                }
            }
        }
    }
}
