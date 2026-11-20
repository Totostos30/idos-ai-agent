import test from 'node:test';
import assert from 'node:assert/strict';
import {weatherDestination} from '../../src/parts.js';

test('weather opens existing widget only when the Now tab is available',()=>{
  assert.equal(weatherDestination({}), 'now');
  assert.equal(weatherDestination({parts:{w_weather:true}}), 'now');
  assert.equal(weatherDestination({parts:{w_weather:false}}), 'detail');
  assert.equal(weatherDestination({hidden_tabs:['now']}), 'detail');
});
