// The code of every view that is loaded when it is first shown. A test file that renders
// one imports this, so the code is there before its tests start. Otherwise the first
// `findBy` of the file waits for it too, and compiling it on a busy machine, as every CI
// run does, can outlast the second that a `findBy` waits.
import '../activity/ActivityPage';
import '../atlas/AtlasPage';
import '../atlas/code/CodeView';
import '../atlas/constellation/Constellation';
import '../atlas/DecisionFixture';
import '../briefing/BriefingPage';
import '../briefing/DailyDiscovery';
import '../briefing/private-review/PrivateReview';
import '../compose/QuickCapture';
import '../inspector/InspectorPage';
import '../review/ReviewPage';
import '../search/SearchPage';
import '../setup/SetupPage';
import '../status/StatusPage';
