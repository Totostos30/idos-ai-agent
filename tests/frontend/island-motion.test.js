import test from 'node:test';
import assert from 'node:assert/strict';
import {timerSeconds} from '../../src/island-motion.js';
test('timer events and restored snapshots show the same seconds remaining',()=>{
 const now=1700000000000;
 assert.equal(timerSeconds({ends_at:now+90000},now),90);
 assert.equal(timerSeconds({ends:(now+90000)/1000},now),90);
 assert.equal(timerSeconds({ends_at:now-1000},now),0);
 assert.equal(timerSeconds({seconds:30},now),30);
});
