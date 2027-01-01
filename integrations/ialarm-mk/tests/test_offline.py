"""Offline regression fixtures: no network or original user credentials."""
import ast
import asyncio
import importlib.util
import pathlib
import types
from datetime import datetime, timezone, timedelta
import unittest
from unittest.mock import Mock

root = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "ialarm-mk"
lib = root / "libpyialarmmk"
spec = importlib.util.spec_from_file_location("zone_state", lib/"zone_state.py")
zone = importlib.util.module_from_spec(spec)
spec.loader.exec_module(zone)

def page(offset, values, total=98, ln=None, err=0):
    return {"Total":total, "Ln":len(values) if ln is None else ln, "Err":err,
            **{f"L{i}": value for i,value in enumerate(values)}}

def fixture(open94=False):
    data = [1]*90 + [1,1,1,9 if open94 else 1,9,1,9,0]
    def reader(offset):
        v=data[offset:offset+10]
        # actual MK7 observations at 0,40,80,90
        ln=len(v) if offset < 40 else 98-offset
        return page(offset,v,ln=ln)
    return data,reader

class Pagination(unittest.TestCase):
    def test_98(self):
        data,reader=fixture()
        seen=[]
        def read(off):
            seen.append(off); return reader(off)
        self.assertEqual(zone.collect_pages(read),data)
        self.assertEqual(seen,list(range(0,98,10)))
    def test_real_wire_change(self):
        before,r=fixture()
        after,r2=fixture(True)
        self.assertEqual(zone.collect_pages(r,90),[1,1,1,1,9,1,9,0])
        self.assertEqual(zone.collect_pages(r2,90),[1,1,1,9,9,1,9,0])
        self.assertEqual([i+1 for i,(a,b) in enumerate(zip(before,after)) if a!=b],[94])
    def test_no_phantom(self):
        _,r=fixture()
        self.assertNotIn(None,zone.collect_pages(r))
    def test_holes(self):
        with self.assertRaises(ValueError):
            zone.collect_pages(lambda _: {"Total":98,"Ln":10,"Err":0,"L0":1,"L2":1})
    def test_empty(self):
        with self.assertRaises(ValueError):
            zone.collect_pages(lambda _:page(0,[],ln=58))
    def test_error(self):
        with self.assertRaises(ValueError):
            zone.collect_pages(lambda _:page(0,[1],err=3))
    def test_total_change(self):
        with self.assertRaises(ValueError):
            zone.collect_pages(lambda off:page(off,[1],total=3 if off==0 else 4))
    def test_unknown_preserved(self):
        self.assertEqual(zone.collect_pages(lambda _:page(0,[None],total=1)),[None])
    def test_empty_total(self):
        self.assertEqual(zone.collect_pages(lambda _:page(0,[],total=0)),[])

class Zones(unittest.TestCase):
    def test_15_named_zones(self):
        states,r=fixture()
        names={**{i:f"radio{i}" for i in range(1,9)},**{i:f"wired{i}" for i in range(91,98)}}
        zones=[{"Name":names.get(i,""),"Type":2} for i in range(1,99)]
        sensors=zone.named_zones(zones,states)
        self.assertEqual(len(sensors),15)
        self.assertEqual(sensors["zone-094"]["index"],93)
        self.assertEqual(sensors["zone-095"]["state"],9)
    def test_mismatch(self):
        with self.assertRaises(ValueError):
            zone.named_zones([{"Name":"x","Type":1}],[])
    def test_flags(self):
        for v in (1,17): self.assertFalse(zone.flags(v)["fault"])
        for v in (9,11,25,27): self.assertTrue(zone.flags(v)["fault"])
        self.assertTrue(zone.flags(25)["battery_low"])
        self.assertFalse(zone.flags(9)["battery_low"])
        self.assertIsNone(zone.flags(None))

# Test actual source methods in a namespace with explicit mocked clients.
class Interface(unittest.TestCase):
    def setUp(self):
        t=ast.parse((lib/"ipyialarmmk.py").read_text())
        cls=next(n for n in t.body if isinstance(n,ast.ClassDef))
        wanted={"_command","_poll_verified","is_sensor_open","set_status"}
        methods=[n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name in wanted]
        self.client=Mock()
        self.ns={"iAlarmMkClient":Mock(return_value=self.client),"flags":zone.flags,"datetime":datetime,"timezone":timezone,"track_observation":zone.track_observation,"reset_observation":zone.reset_observation}
        exec(compile(ast.Module(body=methods,type_ignores=[]),"interface","exec"),self.ns)
        self.s=types.SimpleNamespace(host="fixture",port=0,uid="fake",pwd="fake",
            UNAVAILABLE=6,ARMED_AWAY=0,ALARM_ARMING=5,DISARMED=1,ARMED_STAY=2,TRIGGERED=4,
            status=1,sensors={"zone-094":{"index":93,"state":1}},query_sensor=True,
            logger=Mock(),callback=Mock(),_set_status=Mock(),last_successful_read=None)
    def test_command_ack_readback(self):
        self.client.SetAlarmStatus.return_value={"Err":0}
        self.client.GetAlarmStatus.return_value={"Err":0,"DevStatus":2}
        self.ns["_command"](self.s,2)
        self.s._set_status.assert_called_once_with(2)
        self.client.logout.assert_called_once()
    def test_command_reject(self):
        self.client.SetAlarmStatus.return_value={"Err":7}
        with self.assertRaises(ValueError): self.ns["_command"](self.s,2)
        self.s._set_status.assert_not_called()
        self.client.logout.assert_called_once()
    def test_no_optimistic_state(self):
        self.client.SetAlarmStatus.return_value={"Err":0}
        self.client.GetAlarmStatus.return_value={"Err":0,"DevStatus":1}
        with self.assertRaises(ValueError): self.ns["_command"](self.s,2)
        self.s._set_status.assert_called_once_with(1)
    def test_poll_refresh(self):
        self.client.GetAlarmStatus.return_value={"Err":0,"DevStatus":2}
        self.client.GetByWay.return_value=fixture(True)[0]
        self.assertEqual(self.ns["_poll_verified"](self.s),2)
        self.assertEqual(self.s.sensors["zone-094"]["state"],9)
    def test_poll_sensor_failure(self):
        self.client.GetAlarmStatus.return_value={"Err":0,"DevStatus":1}
        self.client.GetByWay.side_effect=ValueError()
        with self.assertRaises(ValueError): self.ns["_poll_verified"](self.s)
        self.assertIsNone(self.s.sensors["zone-094"]["state"])
        self.assertIsNone(self.s.last_successful_read)
    def test_poll_panel_failure(self):
        self.client.GetAlarmStatus.side_effect=ValueError()
        with self.assertRaises(ValueError): self.ns["_poll_verified"](self.s)
        self.assertEqual(self.s.status,6)
        self.assertIsNone(self.s.sensors["zone-094"]["state"])
    def test_poll_without_sensors(self):
        self.s.query_sensor=False
        self.client.GetAlarmStatus.return_value={"Err":0,"DevStatus":0}
        self.assertEqual(self.ns["_poll_verified"](self.s),0)
        self.client.GetByWay.assert_not_called()
    def test_push_cid(self):
        for cid,state in [(1401,1),(3441,2),(3401,0),(1131,4)]:
            self.ns["set_status"](self.s,{"Cid":cid})
            self.assertEqual(self.s.status,state)
        self.s.callback.reset_mock()
        self.ns["set_status"](self.s,{"Cid":9999})
        self.s.callback.assert_not_called()

    def test_complete_read_advances_freshness(self):
        self.client.GetAlarmStatus.return_value={"Err":0,"DevStatus":1}
        self.client.GetByWay.return_value=fixture()[0]
        before=datetime.now(timezone.utc)
        self.ns["_poll_verified"](self.s)
        self.assertLessEqual(before, self.s.last_successful_read)
        self.assertLessEqual(self.s.last_successful_read, datetime.now(timezone.utc))
    def test_partial_read_retains_old_timestamp(self):
        self.s.last_successful_read=datetime(2026,1,1,tzinfo=timezone.utc)
        old=self.s.last_successful_read
        self.client.GetAlarmStatus.return_value={"Err":0,"DevStatus":1}
        self.client.GetByWay.return_value=[1]*10
        with self.assertRaises(ValueError): self.ns["_poll_verified"](self.s)
        self.assertEqual(self.s.last_successful_read, old)
        self.assertEqual(self.s.status,6)
    def test_panel_error_retains_old_timestamp(self):
        self.s.last_successful_read=datetime(2026,1,1,tzinfo=timezone.utc)
        old=self.s.last_successful_read
        self.client.GetAlarmStatus.return_value={"Err":1,"DevStatus":1}
        with self.assertRaises(ValueError): self.ns["_poll_verified"](self.s)
        self.assertEqual(self.s.last_successful_read, old)
    def test_disabled_zone_query_does_not_create_freshness(self):
        self.s.query_sensor=False
        self.client.GetAlarmStatus.return_value={"Err":0,"DevStatus":1}
        self.ns["_poll_verified"](self.s)
        self.assertIsNone(self.s.last_successful_read)
    def test_push_does_not_create_freshness(self):
        self.ns["set_status"](self.s,{"Cid":3441})
        self.assertIsNone(self.s.last_successful_read)
    def test_command_does_not_create_freshness(self):
        self.client.SetAlarmStatus.return_value={"Err":0}
        self.client.GetAlarmStatus.return_value={"Err":0,"DevStatus":2}
        self.ns["_command"](self.s,2)
        self.assertIsNone(self.s.last_successful_read)
    def test_malformed_numeric_status(self):
        self.client.GetAlarmStatus.return_value={"Err":0,"DevStatus":True}
        with self.assertRaises(ValueError): self.ns["_poll_verified"](self.s)
        self.assertIsNone(self.s.last_successful_read)

class DoorEvidence(unittest.TestCase):
    def setUp(self):
        self.t=datetime(2027,1,1,tzinfo=timezone.utc)
        self.s={}
    def sample(self, raw, seconds, previous):
        zone.track_observation(self.s, raw, self.t+timedelta(seconds=seconds),
                               None if previous is None else self.t+timedelta(seconds=previous))
    def test_initial_is_not_transition(self):
        self.sample(9,0,None)
        self.assertIsNone(self.s["last_observed_transition"])
    def test_open_then_closed(self):
        self.sample(1,0,None)
        self.sample(9,30,0)
        self.assertEqual(self.s["last_observed_transition"],(self.t+timedelta(seconds=30)).isoformat())
        self.sample(1,60,30)
        self.assertEqual(self.s["last_observed_transition"],(self.t+timedelta(seconds=60)).isoformat())
    def test_repeat_does_not_advance(self):
        self.sample(1,0,None)
        self.sample(9,30,0)
        old=self.s["last_observed_transition"]
        self.sample(9,60,30)
        self.assertEqual(old,self.s["last_observed_transition"])
    def test_unknown_to_known_is_not_transition(self):
        self.sample(1,0,None)
        self.sample(33,30,0)
        self.sample(9,60,30)
        self.assertIsNone(self.s["last_observed_transition"])
    def test_disconnect_clears_previous_evidence(self):
        self.sample(1,0,None)
        self.sample(9,30,0)
        zone.reset_observation(self.s)
        self.sample(1,60,30)
        self.assertIsNone(self.s["last_observed_transition"])
    def test_long_gap_is_not_transition(self):
        self.sample(1,0,None)
        self.sample(9,120,0)
        self.assertIsNone(self.s["last_observed_transition"])
    def test_backward_time_is_not_transition(self):
        self.sample(1,30,None)
        self.sample(9,0,30)
        self.assertIsNone(self.s["last_observed_transition"])
    def test_only_real_observed_values_can_count(self):
        for raw in [0,5,11,17,25,33,41,None,True]:
            with self.subTest(raw=raw):
                self.sample(1,0,None)
                self.sample(raw,30,0)
                self.assertIsNone(self.s["last_observed_transition"])

if __name__=="__main__": unittest.main()
