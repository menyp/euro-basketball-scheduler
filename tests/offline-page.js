'use strict';

/**
 * Makes a jsdom page fully offline for tests.
 *
 * The page asks the server for /api/health (and /api/generate etc. when a
 * solve is requested). In tests there is no server: this stub answers every
 * request with a network error, which is what the page already treats as
 * "no server, use the in-page scheduler". Nothing is fetched from the
 * internet, so CI does not depend on a CDN or Google Fonts being reachable.
 */
function installOffline(win) {
  function OfflineXHR() {
    this.readyState = 0;
    this.status = 0;
    this.responseText = '';
    this.response = '';
    this.timeout = 0;
  }
  OfflineXHR.prototype.open = function(method, url) { this._url = url; this.readyState = 1; };
  OfflineXHR.prototype.setRequestHeader = function() {};
  OfflineXHR.prototype.getResponseHeader = function() { return null; };
  OfflineXHR.prototype.getAllResponseHeaders = function() { return ''; };
  OfflineXHR.prototype.abort = function() {};
  OfflineXHR.prototype.addEventListener = function(type, fn) { this['on' + type] = fn; };
  OfflineXHR.prototype.send = function() {
    const xhr = this;
    setTimeout(function() {
      xhr.readyState = 4;
      if (typeof xhr.onreadystatechange === 'function') xhr.onreadystatechange();
      if (typeof xhr.onerror === 'function') xhr.onerror(new Error('offline test: no server'));
      if (typeof xhr.onloadend === 'function') xhr.onloadend();
    }, 0);
  };
  win.XMLHttpRequest = OfflineXHR;
  win.fetch = function() { return Promise.reject(new Error('offline test: no server')); };
}

module.exports = { installOffline };
