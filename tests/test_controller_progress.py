"""Exercise the real QML Controller with a fake Quickshell process; never download."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

try:
    from PySide6.QtCore import QCoreApplication, QEvent, QObject, QUrl
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None

ROOT = Path(__file__).resolve().parents[1]


def variant(value):
    return value.toVariant() if hasattr(value, "toVariant") else value


@unittest.skipIf(QApplication is None, "Optional PySide6 controller fixture")
class ProgressControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.imports = Path(cls.temp.name)
        io = cls.imports / "Quickshell" / "Io"
        io.mkdir(parents=True)
        (io / "qmldir").write_text("module Quickshell.Io\nProcess 1.0 Process.qml\nSplitParser 1.0 SplitParser.qml\n")
        (io / "Process.qml").write_text('''import QtQml
QtObject {
    objectName: "fixture-process"
    property var command: []
    property bool running: false
    property var stdout
    property int terminationSignal: 0
    signal exited(int exitCode, int exitStatus)
    function signal(number) { terminationSignal = number }
}
''')
        (io / "SplitParser.qml").write_text('''import QtQml
QtObject {
    objectName: "fixture-parser"
    property string splitMarker: "\\n"
    signal read(string line)
}
''')

    def setUp(self):
        self.engine=QQmlApplicationEngine()
        self.engine.addImportPath(str(self.imports))
        self.component=QQmlComponent(self.engine,QUrl.fromLocalFile(str(ROOT/"Controller.qml")))
        self.root=self.component.createWithInitialProperties({"instanceId":"fixture","settings":{},
            "services":{"preview":False,"safeMode":False}})
        self.assertIsNotNone(self.root,[e.toString() for e in self.component.errors()])
        self.parser=self.root.findChild(QObject,"fixture-parser")
        self.worker=self.parser.parent()
        self.states=[]
        self.root.stateChanged.connect(lambda: self.states.append(variant(self.root.property("state"))))
        def cleanup():
            self.root.deleteLater()
            self.engine.deleteLater()
            QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
            self.app.processEvents()
        self.addCleanup(cleanup)

    def start(self, count=1):
        urls=" ".join(f"https://example.invalid/{i}" for i in range(count))
        self.assertEqual(variant(self.root.add(urls,"auto"))["added"],count)
        self.assertEqual(self.root.property("runningId"),"job-1")
        self.states.clear()

    def row(self, job_id="job-1"):
        return next(job for job in variant(self.root.property("state"))["jobs"] if job["id"]==job_id)

    def emit(self, event, **fields):
        self.parser.read.emit(json.dumps({"event":event,**fields}))

    def finish(self, code=0):
        self.worker.setProperty("running",False)
        self.worker.exited.emit(code,0)
        self.app.processEvents()

    def wait_for(self, condition):
        until=time.monotonic()+2
        while time.monotonic()<until and not condition():
            QTest.qWait(20)
        self.assertTrue(condition())

    def test_burst_first_immediate_and_latest_timer_sample(self):
        self.start()
        self.emit("progress",percent=1,downloaded=1,total=100)
        self.assertEqual(self.row()["percent"],1)
        for p in range(2,81):
            self.emit("progress",percent=p,downloaded=p,total=100,extra={"unneeded":"fixture"})
        self.parser.read.emit("not json")
        self.assertEqual(len(self.states),1)
        self.assertEqual(self.row()["percent"],1)
        pending=variant(self.root.property("pendingProgress"))
        self.assertEqual(pending["id"],"job-1")
        self.assertEqual(set(pending["event"]),{"event","percent","downloaded","total","speed","eta"})
        self.wait_for(lambda:self.row()["percent"]==80)
        self.assertEqual(len(self.states),2)
        self.assertIsNone(variant(self.root.property("pendingProgress")))
        # After the window passes, sparse progress remains immediately visible.
        QTest.qWait(220)
        self.emit("progress",percent=81,downloaded=81,total=100)
        self.assertEqual(self.row()["percent"],81)
        self.assertEqual(len(self.states),3)

    def test_semantic_events_flush_in_order(self):
        self.start()
        self.emit("progress",percent=5,downloaded=5)
        self.emit("progress",percent=8,downloaded=8)
        self.emit("engine",engine="gallery-dl")
        self.assertEqual(self.states[-2]["jobs"][0]["percent"],8)
        self.assertEqual(self.row()["percent"],None)
        self.assertEqual(self.row()["engine"],"gallery-dl")
        self.emit("progress",downloaded=9)
        self.emit("progress",downloaded=10)
        self.emit("title",title="Fixture")
        self.assertEqual(self.states[-2]["jobs"][0]["downloaded"],10)
        self.assertEqual(self.row()["title"],"Fixture")
        self.emit("progress",percent=45)
        self.emit("progress",percent=60)
        self.emit("cookies",browser="fixture")
        self.assertEqual(self.row()["percent"],60)
        self.assertEqual(self.row()["cookies"],"fixture")
        self.emit("progress",percent=80)
        self.emit("progress",percent=90,downloaded=99,total=100)
        self.emit("file",path="/fixture/item")
        self.emit("done",files=["/fixture/item"],folder="/fixture")
        self.assertEqual(self.row()["status"],"done")
        self.assertEqual(self.row()["downloaded"],99)
        self.assertEqual(self.row()["percent"],100)
        self.assertEqual(self.row()["files"],["/fixture/item"])
        self.finish()
        count=len(self.states)
        QTest.qWait(150)
        self.assertEqual(len(self.states),count)

    def test_exit_cancel_retry_no_pending_spill(self):
        self.start(2)
        self.emit("progress",percent=10,downloaded=10)
        self.emit("progress",percent=20,downloaded=20)
        self.root.cancel("job-1")
        self.assertEqual(self.worker.property("terminationSignal"),15)
        self.assertEqual(self.row()["downloaded"],20)
        self.emit("progress",percent=30,downloaded=30)
        self.emit("progress",percent=40,downloaded=40)
        self.finish(1)
        self.assertEqual(self.row()["status"],"cancelled")
        self.assertEqual(self.row()["downloaded"],40)
        self.assertEqual(self.root.property("runningId"),"job-2")
        self.emit("progress",percent=1,downloaded=1)
        self.assertEqual(self.row("job-2")["downloaded"],1)
        QTest.qWait(150)
        self.assertEqual(self.row("job-2")["downloaded"],1)
        self.emit("progress",percent=3,downloaded=3)
        self.emit("progress",percent=4,downloaded=4)
        self.emit("error",reason="failed",message="fixture failure")
        self.assertEqual(self.row("job-2")["downloaded"],4)
        self.assertEqual(self.row("job-2")["status"],"failed")
        self.finish(1)
        self.assertTrue(self.root.retry("job-2"))
        self.assertEqual(self.root.property("runningId"),"job-2")
        self.emit("progress",percent=2,downloaded=2)
        self.assertEqual(self.row("job-2")["downloaded"],2)
        self.emit("progress",percent=7,downloaded=7)
        self.finish(1)
        self.assertEqual(self.row("job-2")["downloaded"],7)
        self.assertEqual(self.row("job-2")["status"],"failed")
        self.assertIsNone(variant(self.root.property("pendingProgress")))
