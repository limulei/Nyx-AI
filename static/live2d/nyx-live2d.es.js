var rf = Object.defineProperty;
var nf = (i, t, e) => t in i ? rf(i, t, { enumerable: !0, configurable: !0, writable: !0, value: e }) : i[t] = e;
var H = (i, t, e) => nf(i, typeof t != "symbol" ? t + "" : t, e);
function sf(i) {
  var t = this.constructor;
  return this.then(
    function(e) {
      return t.resolve(i()).then(function() {
        return e;
      });
    },
    function(e) {
      return t.resolve(i()).then(function() {
        return t.reject(e);
      });
    }
  );
}
function af(i) {
  var t = this;
  return new t(function(e, r) {
    if (!(i && typeof i.length < "u"))
      return r(
        new TypeError(
          typeof i + " " + i + " is not iterable(cannot read property Symbol(Symbol.iterator))"
        )
      );
    var n = Array.prototype.slice.call(i);
    if (n.length === 0) return e([]);
    var s = n.length;
    function a(h, l) {
      if (l && (typeof l == "object" || typeof l == "function")) {
        var u = l.then;
        if (typeof u == "function") {
          u.call(
            l,
            function(c) {
              a(h, c);
            },
            function(c) {
              n[h] = { status: "rejected", reason: c }, --s === 0 && e(n);
            }
          );
          return;
        }
      }
      n[h] = { status: "fulfilled", value: l }, --s === 0 && e(n);
    }
    for (var o = 0; o < n.length; o++)
      a(o, n[o]);
  });
}
function uu(i, t) {
  this.name = "AggregateError", this.errors = i, this.message = t || "";
}
uu.prototype = Error.prototype;
function of(i) {
  var t = this;
  return new t(function(e, r) {
    if (!(i && typeof i.length < "u"))
      return r(new TypeError("Promise.any accepts an array"));
    var n = Array.prototype.slice.call(i);
    if (n.length === 0) return r();
    for (var s = [], a = 0; a < n.length; a++)
      try {
        t.resolve(n[a]).then(e).catch(function(o) {
          s.push(o), s.length === n.length && r(
            new uu(
              s,
              "All promises were rejected"
            )
          );
        });
      } catch (o) {
        r(o);
      }
  });
}
var hf = setTimeout;
function cu(i) {
  return !!(i && typeof i.length < "u");
}
function lf() {
}
function uf(i, t) {
  return function() {
    i.apply(t, arguments);
  };
}
function Ct(i) {
  if (!(this instanceof Ct))
    throw new TypeError("Promises must be constructed via new");
  if (typeof i != "function") throw new TypeError("not a function");
  this._state = 0, this._handled = !1, this._value = void 0, this._deferreds = [], du(i, this);
}
function fu(i, t) {
  for (; i._state === 3; )
    i = i._value;
  if (i._state === 0) {
    i._deferreds.push(t);
    return;
  }
  i._handled = !0, Ct._immediateFn(function() {
    var e = i._state === 1 ? t.onFulfilled : t.onRejected;
    if (e === null) {
      (i._state === 1 ? ba : vi)(t.promise, i._value);
      return;
    }
    var r;
    try {
      r = e(i._value);
    } catch (n) {
      vi(t.promise, n);
      return;
    }
    ba(t.promise, r);
  });
}
function ba(i, t) {
  try {
    if (t === i)
      throw new TypeError("A promise cannot be resolved with itself.");
    if (t && (typeof t == "object" || typeof t == "function")) {
      var e = t.then;
      if (t instanceof Ct) {
        i._state = 3, i._value = t, Ta(i);
        return;
      } else if (typeof e == "function") {
        du(uf(e, t), i);
        return;
      }
    }
    i._state = 1, i._value = t, Ta(i);
  } catch (r) {
    vi(i, r);
  }
}
function vi(i, t) {
  i._state = 2, i._value = t, Ta(i);
}
function Ta(i) {
  i._state === 2 && i._deferreds.length === 0 && Ct._immediateFn(function() {
    i._handled || Ct._unhandledRejectionFn(i._value);
  });
  for (var t = 0, e = i._deferreds.length; t < e; t++)
    fu(i, i._deferreds[t]);
  i._deferreds = null;
}
function cf(i, t, e) {
  this.onFulfilled = typeof i == "function" ? i : null, this.onRejected = typeof t == "function" ? t : null, this.promise = e;
}
function du(i, t) {
  var e = !1;
  try {
    i(
      function(r) {
        e || (e = !0, ba(t, r));
      },
      function(r) {
        e || (e = !0, vi(t, r));
      }
    );
  } catch (r) {
    if (e) return;
    e = !0, vi(t, r);
  }
}
Ct.prototype.catch = function(i) {
  return this.then(null, i);
};
Ct.prototype.then = function(i, t) {
  var e = new this.constructor(lf);
  return fu(this, new cf(i, t, e)), e;
};
Ct.prototype.finally = sf;
Ct.all = function(i) {
  return new Ct(function(t, e) {
    if (!cu(i))
      return e(new TypeError("Promise.all accepts an array"));
    var r = Array.prototype.slice.call(i);
    if (r.length === 0) return t([]);
    var n = r.length;
    function s(o, h) {
      try {
        if (h && (typeof h == "object" || typeof h == "function")) {
          var l = h.then;
          if (typeof l == "function") {
            l.call(
              h,
              function(u) {
                s(o, u);
              },
              e
            );
            return;
          }
        }
        r[o] = h, --n === 0 && t(r);
      } catch (u) {
        e(u);
      }
    }
    for (var a = 0; a < r.length; a++)
      s(a, r[a]);
  });
};
Ct.any = of;
Ct.allSettled = af;
Ct.resolve = function(i) {
  return i && typeof i == "object" && i.constructor === Ct ? i : new Ct(function(t) {
    t(i);
  });
};
Ct.reject = function(i) {
  return new Ct(function(t, e) {
    e(i);
  });
};
Ct.race = function(i) {
  return new Ct(function(t, e) {
    if (!cu(i))
      return e(new TypeError("Promise.race accepts an array"));
    for (var r = 0, n = i.length; r < n; r++)
      Ct.resolve(i[r]).then(t, e);
  });
};
Ct._immediateFn = // @ts-ignore
typeof setImmediate == "function" && function(i) {
  setImmediate(i);
} || function(i) {
  hf(i, 0);
};
Ct._unhandledRejectionFn = function(t) {
  typeof console < "u" && console && console.warn("Possible Unhandled Promise Rejection:", t);
};
var mn = typeof globalThis < "u" ? globalThis : typeof window < "u" ? window : typeof global < "u" ? global : typeof self < "u" ? self : {};
function so(i) {
  return i && i.__esModule && Object.prototype.hasOwnProperty.call(i, "default") ? i.default : i;
}
function ff(i) {
  if (Object.prototype.hasOwnProperty.call(i, "__esModule")) return i;
  var t = i.default;
  if (typeof t == "function") {
    var e = function r() {
      return this instanceof r ? Reflect.construct(t, arguments, this.constructor) : t.apply(this, arguments);
    };
    e.prototype = t.prototype;
  } else e = {};
  return Object.defineProperty(e, "__esModule", { value: !0 }), Object.keys(i).forEach(function(r) {
    var n = Object.getOwnPropertyDescriptor(i, r);
    Object.defineProperty(e, r, n.get ? n : {
      enumerable: !0,
      get: function() {
        return i[r];
      }
    });
  }), e;
}
/*
object-assign
(c) Sindre Sorhus
@license MIT
*/
var jn, Xo;
function df() {
  if (Xo) return jn;
  Xo = 1;
  var i = Object.getOwnPropertySymbols, t = Object.prototype.hasOwnProperty, e = Object.prototype.propertyIsEnumerable;
  function r(s) {
    if (s == null)
      throw new TypeError("Object.assign cannot be called with null or undefined");
    return Object(s);
  }
  function n() {
    try {
      if (!Object.assign)
        return !1;
      var s = new String("abc");
      if (s[5] = "de", Object.getOwnPropertyNames(s)[0] === "5")
        return !1;
      for (var a = {}, o = 0; o < 10; o++)
        a["_" + String.fromCharCode(o)] = o;
      var h = Object.getOwnPropertyNames(a).map(function(u) {
        return a[u];
      });
      if (h.join("") !== "0123456789")
        return !1;
      var l = {};
      return "abcdefghijklmnopqrst".split("").forEach(function(u) {
        l[u] = u;
      }), Object.keys(Object.assign({}, l)).join("") === "abcdefghijklmnopqrst";
    } catch {
      return !1;
    }
  }
  return jn = n() ? Object.assign : function(s, a) {
    for (var o, h = r(s), l, u = 1; u < arguments.length; u++) {
      o = Object(arguments[u]);
      for (var c in o)
        t.call(o, c) && (h[c] = o[c]);
      if (i) {
        l = i(o);
        for (var f = 0; f < l.length; f++)
          e.call(o, l[f]) && (h[l[f]] = o[l[f]]);
      }
    }
    return h;
  }, jn;
}
var pf = df();
const vf = /* @__PURE__ */ so(pf);
/*!
 * @pixi/polyfill - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/polyfill is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
typeof globalThis > "u" && (typeof self < "u" ? self.globalThis = self : typeof global < "u" && (global.globalThis = global));
globalThis.Promise || (globalThis.Promise = Ct);
Object.assign || (Object.assign = vf);
var mf = 16;
Date.now && Date.prototype.getTime || (Date.now = function() {
  return (/* @__PURE__ */ new Date()).getTime();
});
if (!(globalThis.performance && globalThis.performance.now)) {
  var gf = Date.now();
  globalThis.performance || (globalThis.performance = {}), globalThis.performance.now = function() {
    return Date.now() - gf;
  };
}
var zn = Date.now(), Vo = ["ms", "moz", "webkit", "o"];
for (var Yn = 0; Yn < Vo.length && !globalThis.requestAnimationFrame; ++Yn) {
  var Wn = Vo[Yn];
  globalThis.requestAnimationFrame = globalThis[Wn + "RequestAnimationFrame"], globalThis.cancelAnimationFrame = globalThis[Wn + "CancelAnimationFrame"] || globalThis[Wn + "CancelRequestAnimationFrame"];
}
globalThis.requestAnimationFrame || (globalThis.requestAnimationFrame = function(i) {
  if (typeof i != "function")
    throw new TypeError(i + "is not a function");
  var t = Date.now(), e = mf + zn - t;
  return e < 0 && (e = 0), zn = t, globalThis.self.setTimeout(function() {
    zn = Date.now(), i(performance.now());
  }, e);
});
globalThis.cancelAnimationFrame || (globalThis.cancelAnimationFrame = function(i) {
  return clearTimeout(i);
});
Math.sign || (Math.sign = function(t) {
  return t = Number(t), t === 0 || isNaN(t) ? t : t > 0 ? 1 : -1;
});
Number.isInteger || (Number.isInteger = function(t) {
  return typeof t == "number" && isFinite(t) && Math.floor(t) === t;
});
globalThis.ArrayBuffer || (globalThis.ArrayBuffer = Array);
globalThis.Float32Array || (globalThis.Float32Array = Array);
globalThis.Uint32Array || (globalThis.Uint32Array = Array);
globalThis.Uint16Array || (globalThis.Uint16Array = Array);
globalThis.Uint8Array || (globalThis.Uint8Array = Array);
globalThis.Int32Array || (globalThis.Int32Array = Array);
/*!
 * @pixi/constants - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/constants is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
var je;
(function(i) {
  i[i.WEBGL_LEGACY = 0] = "WEBGL_LEGACY", i[i.WEBGL = 1] = "WEBGL", i[i.WEBGL2 = 2] = "WEBGL2";
})(je || (je = {}));
var mi;
(function(i) {
  i[i.UNKNOWN = 0] = "UNKNOWN", i[i.WEBGL = 1] = "WEBGL", i[i.CANVAS = 2] = "CANVAS";
})(mi || (mi = {}));
var gn;
(function(i) {
  i[i.COLOR = 16384] = "COLOR", i[i.DEPTH = 256] = "DEPTH", i[i.STENCIL = 1024] = "STENCIL";
})(gn || (gn = {}));
var ht;
(function(i) {
  i[i.NORMAL = 0] = "NORMAL", i[i.ADD = 1] = "ADD", i[i.MULTIPLY = 2] = "MULTIPLY", i[i.SCREEN = 3] = "SCREEN", i[i.OVERLAY = 4] = "OVERLAY", i[i.DARKEN = 5] = "DARKEN", i[i.LIGHTEN = 6] = "LIGHTEN", i[i.COLOR_DODGE = 7] = "COLOR_DODGE", i[i.COLOR_BURN = 8] = "COLOR_BURN", i[i.HARD_LIGHT = 9] = "HARD_LIGHT", i[i.SOFT_LIGHT = 10] = "SOFT_LIGHT", i[i.DIFFERENCE = 11] = "DIFFERENCE", i[i.EXCLUSION = 12] = "EXCLUSION", i[i.HUE = 13] = "HUE", i[i.SATURATION = 14] = "SATURATION", i[i.COLOR = 15] = "COLOR", i[i.LUMINOSITY = 16] = "LUMINOSITY", i[i.NORMAL_NPM = 17] = "NORMAL_NPM", i[i.ADD_NPM = 18] = "ADD_NPM", i[i.SCREEN_NPM = 19] = "SCREEN_NPM", i[i.NONE = 20] = "NONE", i[i.SRC_OVER = 0] = "SRC_OVER", i[i.SRC_IN = 21] = "SRC_IN", i[i.SRC_OUT = 22] = "SRC_OUT", i[i.SRC_ATOP = 23] = "SRC_ATOP", i[i.DST_OVER = 24] = "DST_OVER", i[i.DST_IN = 25] = "DST_IN", i[i.DST_OUT = 26] = "DST_OUT", i[i.DST_ATOP = 27] = "DST_ATOP", i[i.ERASE = 26] = "ERASE", i[i.SUBTRACT = 28] = "SUBTRACT", i[i.XOR = 29] = "XOR";
})(ht || (ht = {}));
var ve;
(function(i) {
  i[i.POINTS = 0] = "POINTS", i[i.LINES = 1] = "LINES", i[i.LINE_LOOP = 2] = "LINE_LOOP", i[i.LINE_STRIP = 3] = "LINE_STRIP", i[i.TRIANGLES = 4] = "TRIANGLES", i[i.TRIANGLE_STRIP = 5] = "TRIANGLE_STRIP", i[i.TRIANGLE_FAN = 6] = "TRIANGLE_FAN";
})(ve || (ve = {}));
var K;
(function(i) {
  i[i.RGBA = 6408] = "RGBA", i[i.RGB = 6407] = "RGB", i[i.RG = 33319] = "RG", i[i.RED = 6403] = "RED", i[i.RGBA_INTEGER = 36249] = "RGBA_INTEGER", i[i.RGB_INTEGER = 36248] = "RGB_INTEGER", i[i.RG_INTEGER = 33320] = "RG_INTEGER", i[i.RED_INTEGER = 36244] = "RED_INTEGER", i[i.ALPHA = 6406] = "ALPHA", i[i.LUMINANCE = 6409] = "LUMINANCE", i[i.LUMINANCE_ALPHA = 6410] = "LUMINANCE_ALPHA", i[i.DEPTH_COMPONENT = 6402] = "DEPTH_COMPONENT", i[i.DEPTH_STENCIL = 34041] = "DEPTH_STENCIL";
})(K || (K = {}));
var Er;
(function(i) {
  i[i.TEXTURE_2D = 3553] = "TEXTURE_2D", i[i.TEXTURE_CUBE_MAP = 34067] = "TEXTURE_CUBE_MAP", i[i.TEXTURE_2D_ARRAY = 35866] = "TEXTURE_2D_ARRAY", i[i.TEXTURE_CUBE_MAP_POSITIVE_X = 34069] = "TEXTURE_CUBE_MAP_POSITIVE_X", i[i.TEXTURE_CUBE_MAP_NEGATIVE_X = 34070] = "TEXTURE_CUBE_MAP_NEGATIVE_X", i[i.TEXTURE_CUBE_MAP_POSITIVE_Y = 34071] = "TEXTURE_CUBE_MAP_POSITIVE_Y", i[i.TEXTURE_CUBE_MAP_NEGATIVE_Y = 34072] = "TEXTURE_CUBE_MAP_NEGATIVE_Y", i[i.TEXTURE_CUBE_MAP_POSITIVE_Z = 34073] = "TEXTURE_CUBE_MAP_POSITIVE_Z", i[i.TEXTURE_CUBE_MAP_NEGATIVE_Z = 34074] = "TEXTURE_CUBE_MAP_NEGATIVE_Z";
})(Er || (Er = {}));
var ot;
(function(i) {
  i[i.UNSIGNED_BYTE = 5121] = "UNSIGNED_BYTE", i[i.UNSIGNED_SHORT = 5123] = "UNSIGNED_SHORT", i[i.UNSIGNED_SHORT_5_6_5 = 33635] = "UNSIGNED_SHORT_5_6_5", i[i.UNSIGNED_SHORT_4_4_4_4 = 32819] = "UNSIGNED_SHORT_4_4_4_4", i[i.UNSIGNED_SHORT_5_5_5_1 = 32820] = "UNSIGNED_SHORT_5_5_5_1", i[i.UNSIGNED_INT = 5125] = "UNSIGNED_INT", i[i.UNSIGNED_INT_10F_11F_11F_REV = 35899] = "UNSIGNED_INT_10F_11F_11F_REV", i[i.UNSIGNED_INT_2_10_10_10_REV = 33640] = "UNSIGNED_INT_2_10_10_10_REV", i[i.UNSIGNED_INT_24_8 = 34042] = "UNSIGNED_INT_24_8", i[i.UNSIGNED_INT_5_9_9_9_REV = 35902] = "UNSIGNED_INT_5_9_9_9_REV", i[i.BYTE = 5120] = "BYTE", i[i.SHORT = 5122] = "SHORT", i[i.INT = 5124] = "INT", i[i.FLOAT = 5126] = "FLOAT", i[i.FLOAT_32_UNSIGNED_INT_24_8_REV = 36269] = "FLOAT_32_UNSIGNED_INT_24_8_REV", i[i.HALF_FLOAT = 36193] = "HALF_FLOAT";
})(ot || (ot = {}));
var _n;
(function(i) {
  i[i.FLOAT = 0] = "FLOAT", i[i.INT = 1] = "INT", i[i.UINT = 2] = "UINT";
})(_n || (_n = {}));
var ae;
(function(i) {
  i[i.NEAREST = 0] = "NEAREST", i[i.LINEAR = 1] = "LINEAR";
})(ae || (ae = {}));
var Ie;
(function(i) {
  i[i.CLAMP = 33071] = "CLAMP", i[i.REPEAT = 10497] = "REPEAT", i[i.MIRRORED_REPEAT = 33648] = "MIRRORED_REPEAT";
})(Ie || (Ie = {}));
var ee;
(function(i) {
  i[i.OFF = 0] = "OFF", i[i.POW2 = 1] = "POW2", i[i.ON = 2] = "ON", i[i.ON_MANUAL = 3] = "ON_MANUAL";
})(ee || (ee = {}));
var ge;
(function(i) {
  i[i.NPM = 0] = "NPM", i[i.UNPACK = 1] = "UNPACK", i[i.PMA = 2] = "PMA", i[i.NO_PREMULTIPLIED_ALPHA = 0] = "NO_PREMULTIPLIED_ALPHA", i[i.PREMULTIPLY_ON_UPLOAD = 1] = "PREMULTIPLY_ON_UPLOAD", i[i.PREMULTIPLY_ALPHA = 2] = "PREMULTIPLY_ALPHA", i[i.PREMULTIPLIED_ALPHA = 2] = "PREMULTIPLIED_ALPHA";
})(ge || (ge = {}));
var pe;
(function(i) {
  i[i.NO = 0] = "NO", i[i.YES = 1] = "YES", i[i.AUTO = 2] = "AUTO", i[i.BLEND = 0] = "BLEND", i[i.CLEAR = 1] = "CLEAR", i[i.BLIT = 2] = "BLIT";
})(pe || (pe = {}));
var yn;
(function(i) {
  i[i.AUTO = 0] = "AUTO", i[i.MANUAL = 1] = "MANUAL";
})(yn || (yn = {}));
var te;
(function(i) {
  i.LOW = "lowp", i.MEDIUM = "mediump", i.HIGH = "highp";
})(te || (te = {}));
var Ft;
(function(i) {
  i[i.NONE = 0] = "NONE", i[i.SCISSOR = 1] = "SCISSOR", i[i.STENCIL = 2] = "STENCIL", i[i.SPRITE = 3] = "SPRITE", i[i.COLOR = 4] = "COLOR";
})(Ft || (Ft = {}));
var Ho;
(function(i) {
  i[i.RED = 1] = "RED", i[i.GREEN = 2] = "GREEN", i[i.BLUE = 4] = "BLUE", i[i.ALPHA = 8] = "ALPHA";
})(Ho || (Ho = {}));
var St;
(function(i) {
  i[i.NONE = 0] = "NONE", i[i.LOW = 2] = "LOW", i[i.MEDIUM = 4] = "MEDIUM", i[i.HIGH = 8] = "HIGH";
})(St || (St = {}));
var Re;
(function(i) {
  i[i.ELEMENT_ARRAY_BUFFER = 34963] = "ELEMENT_ARRAY_BUFFER", i[i.ARRAY_BUFFER = 34962] = "ARRAY_BUFFER", i[i.UNIFORM_BUFFER = 35345] = "UNIFORM_BUFFER";
})(Re || (Re = {}));
/*!
 * @pixi/settings - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/settings is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
var _f = {
  /**
   * Creates a canvas element of the given size.
   * This canvas is created using the browser's native canvas element.
   * @param width - width of the canvas
   * @param height - height of the canvas
   */
  createCanvas: function(i, t) {
    var e = document.createElement("canvas");
    return e.width = i, e.height = t, e;
  },
  getWebGLRenderingContext: function() {
    return WebGLRenderingContext;
  },
  getNavigator: function() {
    return navigator;
  },
  getBaseUrl: function() {
    var i;
    return (i = document.baseURI) !== null && i !== void 0 ? i : window.location.href;
  },
  fetch: function(i, t) {
    return fetch(i, t);
  }
}, qn = /iPhone/i, jo = /iPod/i, zo = /iPad/i, Yo = /\biOS-universal(?:.+)Mac\b/i, $n = /\bAndroid(?:.+)Mobile\b/i, Wo = /Android/i, Fr = /(?:SD4930UR|\bSilk(?:.+)Mobile\b)/i, Ni = /Silk/i, Ne = /Windows Phone/i, qo = /\bWindows(?:.+)ARM\b/i, $o = /BlackBerry/i, Zo = /BB10/i, Ko = /Opera Mini/i, Jo = /\b(CriOS|Chrome)(?:.+)Mobile/i, Qo = /Mobile(?:.+)Firefox\b/i, th = function(i) {
  return typeof i < "u" && i.platform === "MacIntel" && typeof i.maxTouchPoints == "number" && i.maxTouchPoints > 1 && typeof MSStream > "u";
};
function yf(i) {
  return function(t) {
    return t.test(i);
  };
}
function xf(i) {
  var t = {
    userAgent: "",
    platform: "",
    maxTouchPoints: 0
  };
  !i && typeof navigator < "u" ? t = {
    userAgent: navigator.userAgent,
    platform: navigator.platform,
    maxTouchPoints: navigator.maxTouchPoints || 0
  } : typeof i == "string" ? t.userAgent = i : i && i.userAgent && (t = {
    userAgent: i.userAgent,
    platform: i.platform,
    maxTouchPoints: i.maxTouchPoints || 0
  });
  var e = t.userAgent, r = e.split("[FBAN");
  typeof r[1] < "u" && (e = r[0]), r = e.split("Twitter"), typeof r[1] < "u" && (e = r[0]);
  var n = yf(e), s = {
    apple: {
      phone: n(qn) && !n(Ne),
      ipod: n(jo),
      tablet: !n(qn) && (n(zo) || th(t)) && !n(Ne),
      universal: n(Yo),
      device: (n(qn) || n(jo) || n(zo) || n(Yo) || th(t)) && !n(Ne)
    },
    amazon: {
      phone: n(Fr),
      tablet: !n(Fr) && n(Ni),
      device: n(Fr) || n(Ni)
    },
    android: {
      phone: !n(Ne) && n(Fr) || !n(Ne) && n($n),
      tablet: !n(Ne) && !n(Fr) && !n($n) && (n(Ni) || n(Wo)),
      device: !n(Ne) && (n(Fr) || n(Ni) || n($n) || n(Wo)) || n(/\bokhttp\b/i)
    },
    windows: {
      phone: n(Ne),
      tablet: n(qo),
      device: n(Ne) || n(qo)
    },
    other: {
      blackberry: n($o),
      blackberry10: n(Zo),
      opera: n(Ko),
      firefox: n(Qo),
      chrome: n(Jo),
      device: n($o) || n(Zo) || n(Ko) || n(Qo) || n(Jo)
    },
    any: !1,
    phone: !1,
    tablet: !1
  };
  return s.any = s.apple.device || s.android.device || s.windows.device || s.other.device, s.phone = s.apple.phone || s.android.phone || s.windows.phone, s.tablet = s.apple.tablet || s.android.tablet || s.windows.tablet, s;
}
var Ae = xf(globalThis.navigator);
function bf() {
  return !Ae.apple.device;
}
function Tf(i) {
  var t = !0;
  if (Ae.tablet || Ae.phone) {
    if (Ae.apple.device) {
      var e = navigator.userAgent.match(/OS (\d+)_(\d+)?/);
      if (e) {
        var r = parseInt(e[1], 10);
        r < 11 && (t = !1);
      }
    }
    if (Ae.android.device) {
      var e = navigator.userAgent.match(/Android\s([0-9.]*)/);
      if (e) {
        var r = parseInt(e[1], 10);
        r < 7 && (t = !1);
      }
    }
  }
  return t ? i : 4;
}
var it = {
  /**
   * This adapter is used to call methods that are platform dependent.
   * For example `document.createElement` only runs on the web but fails in node environments.
   * This allows us to support more platforms by abstracting away specific implementations per platform.
   *
   * By default the adapter is set to work in the browser. However you can create your own
   * by implementing the `IAdapter` interface. See `IAdapter` for more information.
   * @name ADAPTER
   * @memberof PIXI.settings
   * @type {PIXI.IAdapter}
   * @default PIXI.BrowserAdapter
   */
  ADAPTER: _f,
  /**
   * If set to true WebGL will attempt make textures mimpaped by default.
   * Mipmapping will only succeed if the base texture uploaded has power of two dimensions.
   * @static
   * @name MIPMAP_TEXTURES
   * @memberof PIXI.settings
   * @type {PIXI.MIPMAP_MODES}
   * @default PIXI.MIPMAP_MODES.POW2
   */
  MIPMAP_TEXTURES: ee.POW2,
  /**
   * Default anisotropic filtering level of textures.
   * Usually from 0 to 16
   * @static
   * @name ANISOTROPIC_LEVEL
   * @memberof PIXI.settings
   * @type {number}
   * @default 0
   */
  ANISOTROPIC_LEVEL: 0,
  /**
   * Default resolution / device pixel ratio of the renderer.
   * @static
   * @name RESOLUTION
   * @memberof PIXI.settings
   * @type {number}
   * @default 1
   */
  RESOLUTION: 1,
  /**
   * Default filter resolution.
   * @static
   * @name FILTER_RESOLUTION
   * @memberof PIXI.settings
   * @type {number}
   * @default 1
   */
  FILTER_RESOLUTION: 1,
  /**
   * Default filter samples.
   * @static
   * @name FILTER_MULTISAMPLE
   * @memberof PIXI.settings
   * @type {PIXI.MSAA_QUALITY}
   * @default PIXI.MSAA_QUALITY.NONE
   */
  FILTER_MULTISAMPLE: St.NONE,
  /**
   * The maximum textures that this device supports.
   * @static
   * @name SPRITE_MAX_TEXTURES
   * @memberof PIXI.settings
   * @type {number}
   * @default 32
   */
  SPRITE_MAX_TEXTURES: Tf(32),
  // TODO: maybe change to SPRITE.BATCH_SIZE: 2000
  // TODO: maybe add PARTICLE.BATCH_SIZE: 15000
  /**
   * The default sprite batch size.
   *
   * The default aims to balance desktop and mobile devices.
   * @static
   * @name SPRITE_BATCH_SIZE
   * @memberof PIXI.settings
   * @type {number}
   * @default 4096
   */
  SPRITE_BATCH_SIZE: 4096,
  /**
   * The default render options if none are supplied to {@link PIXI.Renderer}
   * or {@link PIXI.CanvasRenderer}.
   * @static
   * @name RENDER_OPTIONS
   * @memberof PIXI.settings
   * @type {object}
   * @property {boolean} [antialias=false] - {@link PIXI.IRendererOptions.antialias}
   * @property {boolean} [autoDensity=false] - {@link PIXI.IRendererOptions.autoDensity}
   * @property {number} [backgroundAlpha=1] - {@link PIXI.IRendererOptions.backgroundAlpha}
   * @property {number} [backgroundColor=0x000000] - {@link PIXI.IRendererOptions.backgroundColor}
   * @property {boolean} [clearBeforeRender=true] - {@link PIXI.IRendererOptions.clearBeforeRender}
   * @property {number} [height=600] - {@link PIXI.IRendererOptions.height}
   * @property {boolean} [preserveDrawingBuffer=false] - {@link PIXI.IRendererOptions.preserveDrawingBuffer}
   * @property {boolean|'notMultiplied'} [useContextAlpha=true] - {@link PIXI.IRendererOptions.useContextAlpha}
   * @property {HTMLCanvasElement} [view=null] - {@link PIXI.IRendererOptions.view}
   * @property {number} [width=800] - {@link PIXI.IRendererOptions.width}
   */
  RENDER_OPTIONS: {
    view: null,
    width: 800,
    height: 600,
    autoDensity: !1,
    backgroundColor: 0,
    backgroundAlpha: 1,
    useContextAlpha: !0,
    clearBeforeRender: !0,
    antialias: !1,
    preserveDrawingBuffer: !1
  },
  /**
   * Default Garbage Collection mode.
   * @static
   * @name GC_MODE
   * @memberof PIXI.settings
   * @type {PIXI.GC_MODES}
   * @default PIXI.GC_MODES.AUTO
   */
  GC_MODE: yn.AUTO,
  /**
   * Default Garbage Collection max idle.
   * @static
   * @name GC_MAX_IDLE
   * @memberof PIXI.settings
   * @type {number}
   * @default 3600
   */
  GC_MAX_IDLE: 3600,
  /**
   * Default Garbage Collection maximum check count.
   * @static
   * @name GC_MAX_CHECK_COUNT
   * @memberof PIXI.settings
   * @type {number}
   * @default 600
   */
  GC_MAX_CHECK_COUNT: 600,
  /**
   * Default wrap modes that are supported by pixi.
   * @static
   * @name WRAP_MODE
   * @memberof PIXI.settings
   * @type {PIXI.WRAP_MODES}
   * @default PIXI.WRAP_MODES.CLAMP
   */
  WRAP_MODE: Ie.CLAMP,
  /**
   * Default scale mode for textures.
   * @static
   * @name SCALE_MODE
   * @memberof PIXI.settings
   * @type {PIXI.SCALE_MODES}
   * @default PIXI.SCALE_MODES.LINEAR
   */
  SCALE_MODE: ae.LINEAR,
  /**
   * Default specify float precision in vertex shader.
   * @static
   * @name PRECISION_VERTEX
   * @memberof PIXI.settings
   * @type {PIXI.PRECISION}
   * @default PIXI.PRECISION.HIGH
   */
  PRECISION_VERTEX: te.HIGH,
  /**
   * Default specify float precision in fragment shader.
   * iOS is best set at highp due to https://github.com/pixijs/pixi.js/issues/3742
   * @static
   * @name PRECISION_FRAGMENT
   * @memberof PIXI.settings
   * @type {PIXI.PRECISION}
   * @default PIXI.PRECISION.MEDIUM
   */
  PRECISION_FRAGMENT: Ae.apple.device ? te.HIGH : te.MEDIUM,
  /**
   * Can we upload the same buffer in a single frame?
   * @static
   * @name CAN_UPLOAD_SAME_BUFFER
   * @memberof PIXI.settings
   * @type {boolean}
   */
  CAN_UPLOAD_SAME_BUFFER: bf(),
  /**
   * Enables bitmap creation before image load. This feature is experimental.
   * @static
   * @name CREATE_IMAGE_BITMAP
   * @memberof PIXI.settings
   * @type {boolean}
   * @default false
   */
  CREATE_IMAGE_BITMAP: !1,
  /**
   * If true PixiJS will Math.floor() x/y values when rendering, stopping pixel interpolation.
   * Advantages can include sharper image quality (like text) and faster rendering on canvas.
   * The main disadvantage is movement of objects may appear less smooth.
   * @static
   * @constant
   * @memberof PIXI.settings
   * @type {boolean}
   * @default false
   */
  ROUND_PIXELS: !1
}, Zn = { exports: {} }, eh;
function Ef() {
  return eh || (eh = 1, (function(i) {
    var t = Object.prototype.hasOwnProperty, e = "~";
    function r() {
    }
    Object.create && (r.prototype = /* @__PURE__ */ Object.create(null), new r().__proto__ || (e = !1));
    function n(h, l, u) {
      this.fn = h, this.context = l, this.once = u || !1;
    }
    function s(h, l, u, c, f) {
      if (typeof u != "function")
        throw new TypeError("The listener must be a function");
      var p = new n(u, c || h, f), v = e ? e + l : l;
      return h._events[v] ? h._events[v].fn ? h._events[v] = [h._events[v], p] : h._events[v].push(p) : (h._events[v] = p, h._eventsCount++), h;
    }
    function a(h, l) {
      --h._eventsCount === 0 ? h._events = new r() : delete h._events[l];
    }
    function o() {
      this._events = new r(), this._eventsCount = 0;
    }
    o.prototype.eventNames = function() {
      var l = [], u, c;
      if (this._eventsCount === 0) return l;
      for (c in u = this._events)
        t.call(u, c) && l.push(e ? c.slice(1) : c);
      return Object.getOwnPropertySymbols ? l.concat(Object.getOwnPropertySymbols(u)) : l;
    }, o.prototype.listeners = function(l) {
      var u = e ? e + l : l, c = this._events[u];
      if (!c) return [];
      if (c.fn) return [c.fn];
      for (var f = 0, p = c.length, v = new Array(p); f < p; f++)
        v[f] = c[f].fn;
      return v;
    }, o.prototype.listenerCount = function(l) {
      var u = e ? e + l : l, c = this._events[u];
      return c ? c.fn ? 1 : c.length : 0;
    }, o.prototype.emit = function(l, u, c, f, p, v) {
      var m = e ? e + l : l;
      if (!this._events[m]) return !1;
      var d = this._events[m], x = arguments.length, S, C;
      if (d.fn) {
        switch (d.once && this.removeListener(l, d.fn, void 0, !0), x) {
          case 1:
            return d.fn.call(d.context), !0;
          case 2:
            return d.fn.call(d.context, u), !0;
          case 3:
            return d.fn.call(d.context, u, c), !0;
          case 4:
            return d.fn.call(d.context, u, c, f), !0;
          case 5:
            return d.fn.call(d.context, u, c, f, p), !0;
          case 6:
            return d.fn.call(d.context, u, c, f, p, v), !0;
        }
        for (C = 1, S = new Array(x - 1); C < x; C++)
          S[C - 1] = arguments[C];
        d.fn.apply(d.context, S);
      } else {
        var D = d.length, y;
        for (C = 0; C < D; C++)
          switch (d[C].once && this.removeListener(l, d[C].fn, void 0, !0), x) {
            case 1:
              d[C].fn.call(d[C].context);
              break;
            case 2:
              d[C].fn.call(d[C].context, u);
              break;
            case 3:
              d[C].fn.call(d[C].context, u, c);
              break;
            case 4:
              d[C].fn.call(d[C].context, u, c, f);
              break;
            default:
              if (!S) for (y = 1, S = new Array(x - 1); y < x; y++)
                S[y - 1] = arguments[y];
              d[C].fn.apply(d[C].context, S);
          }
      }
      return !0;
    }, o.prototype.on = function(l, u, c) {
      return s(this, l, u, c, !1);
    }, o.prototype.once = function(l, u, c) {
      return s(this, l, u, c, !0);
    }, o.prototype.removeListener = function(l, u, c, f) {
      var p = e ? e + l : l;
      if (!this._events[p]) return this;
      if (!u)
        return a(this, p), this;
      var v = this._events[p];
      if (v.fn)
        v.fn === u && (!f || v.once) && (!c || v.context === c) && a(this, p);
      else {
        for (var m = 0, d = [], x = v.length; m < x; m++)
          (v[m].fn !== u || f && !v[m].once || c && v[m].context !== c) && d.push(v[m]);
        d.length ? this._events[p] = d.length === 1 ? d[0] : d : a(this, p);
      }
      return this;
    }, o.prototype.removeAllListeners = function(l) {
      var u;
      return l ? (u = e ? e + l : l, this._events[u] && a(this, u)) : (this._events = new r(), this._eventsCount = 0), this;
    }, o.prototype.off = o.prototype.removeListener, o.prototype.addListener = o.prototype.on, o.prefixed = e, o.EventEmitter = o, i.exports = o;
  })(Zn)), Zn.exports;
}
var Sf = Ef();
const ir = /* @__PURE__ */ so(Sf);
var Ui = { exports: {} }, rh;
function wf() {
  if (rh) return Ui.exports;
  rh = 1, Ui.exports = i, Ui.exports.default = i;
  function i(T, M, P) {
    P = P || 2;
    var O = M && M.length, E = O ? M[0] * P : T.length, _ = t(T, 0, E, P, !0), A = [];
    if (!_ || _.next === _.prev) return A;
    var w, k, V, Y, W, $, J;
    if (O && (_ = h(T, M, _, P)), T.length > 80 * P) {
      w = V = T[0], k = Y = T[1];
      for (var j = P; j < E; j += P)
        W = T[j], $ = T[j + 1], W < w && (w = W), $ < k && (k = $), W > V && (V = W), $ > Y && (Y = $);
      J = Math.max(V - w, Y - k), J = J !== 0 ? 32767 / J : 0;
    }
    return r(_, A, P, w, k, J, 0), A;
  }
  function t(T, M, P, O, E) {
    var _, A;
    if (E === X(T, M, P, O) > 0)
      for (_ = M; _ < P; _ += O) A = N(_, T[_], T[_ + 1], A);
    else
      for (_ = P - O; _ >= M; _ -= O) A = N(_, T[_], T[_ + 1], A);
    return A && D(A, A.next) && (G(A), A = A.next), A;
  }
  function e(T, M) {
    if (!T) return T;
    M || (M = T);
    var P = T, O;
    do
      if (O = !1, !P.steiner && (D(P, P.next) || C(P.prev, P, P.next) === 0)) {
        if (G(P), P = M = P.prev, P === P.next) break;
        O = !0;
      } else
        P = P.next;
    while (O || P !== M);
    return M;
  }
  function r(T, M, P, O, E, _, A) {
    if (T) {
      !A && _ && p(T, O, E, _);
      for (var w = T, k, V; T.prev !== T.next; ) {
        if (k = T.prev, V = T.next, _ ? s(T, O, E, _) : n(T)) {
          M.push(k.i / P | 0), M.push(T.i / P | 0), M.push(V.i / P | 0), G(T), T = V.next, w = V.next;
          continue;
        }
        if (T = V, T === w) {
          A ? A === 1 ? (T = a(e(T), M, P), r(T, M, P, O, E, _, 2)) : A === 2 && o(T, M, P, O, E, _) : r(e(T), M, P, O, E, _, 1);
          break;
        }
      }
    }
  }
  function n(T) {
    var M = T.prev, P = T, O = T.next;
    if (C(M, P, O) >= 0) return !1;
    for (var E = M.x, _ = P.x, A = O.x, w = M.y, k = P.y, V = O.y, Y = E < _ ? E < A ? E : A : _ < A ? _ : A, W = w < k ? w < V ? w : V : k < V ? k : V, $ = E > _ ? E > A ? E : A : _ > A ? _ : A, J = w > k ? w > V ? w : V : k > V ? k : V, j = O.next; j !== M; ) {
      if (j.x >= Y && j.x <= $ && j.y >= W && j.y <= J && x(E, w, _, k, A, V, j.x, j.y) && C(j.prev, j, j.next) >= 0) return !1;
      j = j.next;
    }
    return !0;
  }
  function s(T, M, P, O) {
    var E = T.prev, _ = T, A = T.next;
    if (C(E, _, A) >= 0) return !1;
    for (var w = E.x, k = _.x, V = A.x, Y = E.y, W = _.y, $ = A.y, J = w < k ? w < V ? w : V : k < V ? k : V, j = Y < W ? Y < $ ? Y : $ : W < $ ? W : $, Q = w > k ? w > V ? w : V : k > V ? k : V, tt = Y > W ? Y > $ ? Y : $ : W > $ ? W : $, q = m(J, j, M, P, O), Z = m(Q, tt, M, P, O), et = T.prevZ, rt = T.nextZ; et && et.z >= q && rt && rt.z <= Z; ) {
      if (et.x >= J && et.x <= Q && et.y >= j && et.y <= tt && et !== E && et !== A && x(w, Y, k, W, V, $, et.x, et.y) && C(et.prev, et, et.next) >= 0 || (et = et.prevZ, rt.x >= J && rt.x <= Q && rt.y >= j && rt.y <= tt && rt !== E && rt !== A && x(w, Y, k, W, V, $, rt.x, rt.y) && C(rt.prev, rt, rt.next) >= 0)) return !1;
      rt = rt.nextZ;
    }
    for (; et && et.z >= q; ) {
      if (et.x >= J && et.x <= Q && et.y >= j && et.y <= tt && et !== E && et !== A && x(w, Y, k, W, V, $, et.x, et.y) && C(et.prev, et, et.next) >= 0) return !1;
      et = et.prevZ;
    }
    for (; rt && rt.z <= Z; ) {
      if (rt.x >= J && rt.x <= Q && rt.y >= j && rt.y <= tt && rt !== E && rt !== A && x(w, Y, k, W, V, $, rt.x, rt.y) && C(rt.prev, rt, rt.next) >= 0) return !1;
      rt = rt.nextZ;
    }
    return !0;
  }
  function a(T, M, P) {
    var O = T;
    do {
      var E = O.prev, _ = O.next.next;
      !D(E, _) && y(E, O, O.next, _) && R(E, _) && R(_, E) && (M.push(E.i / P | 0), M.push(O.i / P | 0), M.push(_.i / P | 0), G(O), G(O.next), O = T = _), O = O.next;
    } while (O !== T);
    return e(O);
  }
  function o(T, M, P, O, E, _) {
    var A = T;
    do {
      for (var w = A.next.next; w !== A.prev; ) {
        if (A.i !== w.i && S(A, w)) {
          var k = U(A, w);
          A = e(A, A.next), k = e(k, k.next), r(A, M, P, O, E, _, 0), r(k, M, P, O, E, _, 0);
          return;
        }
        w = w.next;
      }
      A = A.next;
    } while (A !== T);
  }
  function h(T, M, P, O) {
    var E = [], _, A, w, k, V;
    for (_ = 0, A = M.length; _ < A; _++)
      w = M[_] * O, k = _ < A - 1 ? M[_ + 1] * O : T.length, V = t(T, w, k, O, !1), V === V.next && (V.steiner = !0), E.push(d(V));
    for (E.sort(l), _ = 0; _ < E.length; _++)
      P = u(E[_], P);
    return P;
  }
  function l(T, M) {
    return T.x - M.x;
  }
  function u(T, M) {
    var P = c(T, M);
    if (!P)
      return M;
    var O = U(P, T);
    return e(O, O.next), e(P, P.next);
  }
  function c(T, M) {
    var P = M, O = T.x, E = T.y, _ = -1 / 0, A;
    do {
      if (E <= P.y && E >= P.next.y && P.next.y !== P.y) {
        var w = P.x + (E - P.y) * (P.next.x - P.x) / (P.next.y - P.y);
        if (w <= O && w > _ && (_ = w, A = P.x < P.next.x ? P : P.next, w === O))
          return A;
      }
      P = P.next;
    } while (P !== M);
    if (!A) return null;
    var k = A, V = A.x, Y = A.y, W = 1 / 0, $;
    P = A;
    do
      O >= P.x && P.x >= V && O !== P.x && x(E < Y ? O : _, E, V, Y, E < Y ? _ : O, E, P.x, P.y) && ($ = Math.abs(E - P.y) / (O - P.x), R(P, T) && ($ < W || $ === W && (P.x > A.x || P.x === A.x && f(A, P))) && (A = P, W = $)), P = P.next;
    while (P !== k);
    return A;
  }
  function f(T, M) {
    return C(T.prev, T, M.prev) < 0 && C(M.next, T, T.next) < 0;
  }
  function p(T, M, P, O) {
    var E = T;
    do
      E.z === 0 && (E.z = m(E.x, E.y, M, P, O)), E.prevZ = E.prev, E.nextZ = E.next, E = E.next;
    while (E !== T);
    E.prevZ.nextZ = null, E.prevZ = null, v(E);
  }
  function v(T) {
    var M, P, O, E, _, A, w, k, V = 1;
    do {
      for (P = T, T = null, _ = null, A = 0; P; ) {
        for (A++, O = P, w = 0, M = 0; M < V && (w++, O = O.nextZ, !!O); M++)
          ;
        for (k = V; w > 0 || k > 0 && O; )
          w !== 0 && (k === 0 || !O || P.z <= O.z) ? (E = P, P = P.nextZ, w--) : (E = O, O = O.nextZ, k--), _ ? _.nextZ = E : T = E, E.prevZ = _, _ = E;
        P = O;
      }
      _.nextZ = null, V *= 2;
    } while (A > 1);
    return T;
  }
  function m(T, M, P, O, E) {
    return T = (T - P) * E | 0, M = (M - O) * E | 0, T = (T | T << 8) & 16711935, T = (T | T << 4) & 252645135, T = (T | T << 2) & 858993459, T = (T | T << 1) & 1431655765, M = (M | M << 8) & 16711935, M = (M | M << 4) & 252645135, M = (M | M << 2) & 858993459, M = (M | M << 1) & 1431655765, T | M << 1;
  }
  function d(T) {
    var M = T, P = T;
    do
      (M.x < P.x || M.x === P.x && M.y < P.y) && (P = M), M = M.next;
    while (M !== T);
    return P;
  }
  function x(T, M, P, O, E, _, A, w) {
    return (E - A) * (M - w) >= (T - A) * (_ - w) && (T - A) * (O - w) >= (P - A) * (M - w) && (P - A) * (_ - w) >= (E - A) * (O - w);
  }
  function S(T, M) {
    return T.next.i !== M.i && T.prev.i !== M.i && !B(T, M) && // dones't intersect other edges
    (R(T, M) && R(M, T) && L(T, M) && // locally visible
    (C(T.prev, T, M.prev) || C(T, M.prev, M)) || // does not create opposite-facing sectors
    D(T, M) && C(T.prev, T, T.next) > 0 && C(M.prev, M, M.next) > 0);
  }
  function C(T, M, P) {
    return (M.y - T.y) * (P.x - M.x) - (M.x - T.x) * (P.y - M.y);
  }
  function D(T, M) {
    return T.x === M.x && T.y === M.y;
  }
  function y(T, M, P, O) {
    var E = g(C(T, M, P)), _ = g(C(T, M, O)), A = g(C(P, O, T)), w = g(C(P, O, M));
    return !!(E !== _ && A !== w || E === 0 && b(T, P, M) || _ === 0 && b(T, O, M) || A === 0 && b(P, T, O) || w === 0 && b(P, M, O));
  }
  function b(T, M, P) {
    return M.x <= Math.max(T.x, P.x) && M.x >= Math.min(T.x, P.x) && M.y <= Math.max(T.y, P.y) && M.y >= Math.min(T.y, P.y);
  }
  function g(T) {
    return T > 0 ? 1 : T < 0 ? -1 : 0;
  }
  function B(T, M) {
    var P = T;
    do {
      if (P.i !== T.i && P.next.i !== T.i && P.i !== M.i && P.next.i !== M.i && y(P, P.next, T, M)) return !0;
      P = P.next;
    } while (P !== T);
    return !1;
  }
  function R(T, M) {
    return C(T.prev, T, T.next) < 0 ? C(T, M, T.next) >= 0 && C(T, T.prev, M) >= 0 : C(T, M, T.prev) < 0 || C(T, T.next, M) < 0;
  }
  function L(T, M) {
    var P = T, O = !1, E = (T.x + M.x) / 2, _ = (T.y + M.y) / 2;
    do
      P.y > _ != P.next.y > _ && P.next.y !== P.y && E < (P.next.x - P.x) * (_ - P.y) / (P.next.y - P.y) + P.x && (O = !O), P = P.next;
    while (P !== T);
    return O;
  }
  function U(T, M) {
    var P = new z(T.i, T.x, T.y), O = new z(M.i, M.x, M.y), E = T.next, _ = M.prev;
    return T.next = M, M.prev = T, P.next = E, E.prev = P, O.next = P, P.prev = O, _.next = O, O.prev = _, O;
  }
  function N(T, M, P, O) {
    var E = new z(T, M, P);
    return O ? (E.next = O.next, E.prev = O, O.next.prev = E, O.next = E) : (E.prev = E, E.next = E), E;
  }
  function G(T) {
    T.next.prev = T.prev, T.prev.next = T.next, T.prevZ && (T.prevZ.nextZ = T.nextZ), T.nextZ && (T.nextZ.prevZ = T.prevZ);
  }
  function z(T, M, P) {
    this.i = T, this.x = M, this.y = P, this.prev = null, this.next = null, this.z = 0, this.prevZ = null, this.nextZ = null, this.steiner = !1;
  }
  i.deviation = function(T, M, P, O) {
    var E = M && M.length, _ = E ? M[0] * P : T.length, A = Math.abs(X(T, 0, _, P));
    if (E)
      for (var w = 0, k = M.length; w < k; w++) {
        var V = M[w] * P, Y = w < k - 1 ? M[w + 1] * P : T.length;
        A -= Math.abs(X(T, V, Y, P));
      }
    var W = 0;
    for (w = 0; w < O.length; w += 3) {
      var $ = O[w] * P, J = O[w + 1] * P, j = O[w + 2] * P;
      W += Math.abs(
        (T[$] - T[j]) * (T[J + 1] - T[$ + 1]) - (T[$] - T[J]) * (T[j + 1] - T[$ + 1])
      );
    }
    return A === 0 && W === 0 ? 0 : Math.abs((W - A) / A);
  };
  function X(T, M, P, O) {
    for (var E = 0, _ = M, A = P - O; _ < P; _ += O)
      E += (T[A] - T[_]) * (T[_ + 1] + T[A + 1]), A = _;
    return E;
  }
  return i.flatten = function(T) {
    for (var M = T[0][0].length, P = { vertices: [], holes: [], dimensions: M }, O = 0, E = 0; E < T.length; E++) {
      for (var _ = 0; _ < T[E].length; _++)
        for (var A = 0; A < M; A++) P.vertices.push(T[E][_][A]);
      E > 0 && (O += T[E - 1].length, P.holes.push(O));
    }
    return P;
  }, Ui.exports;
}
var Pf = wf();
const pu = /* @__PURE__ */ so(Pf);
var sr = {}, li = { exports: {} };
/*! https://mths.be/punycode v1.4.1 by @mathias */
var Mf = li.exports, ih;
function Cf() {
  return ih || (ih = 1, (function(i, t) {
    (function(e) {
      var r = t && !t.nodeType && t, n = i && !i.nodeType && i, s = typeof mn == "object" && mn;
      (s.global === s || s.window === s || s.self === s) && (e = s);
      var a, o = 2147483647, h = 36, l = 1, u = 26, c = 38, f = 700, p = 72, v = 128, m = "-", d = /^xn--/, x = /[^\x20-\x7E]/, S = /[\x2E\u3002\uFF0E\uFF61]/g, C = {
        overflow: "Overflow: input needs wider integers to process",
        "not-basic": "Illegal input >= 0x80 (not a basic code point)",
        "invalid-input": "Invalid input"
      }, D = h - l, y = Math.floor, b = String.fromCharCode, g;
      function B(E) {
        throw new RangeError(C[E]);
      }
      function R(E, _) {
        for (var A = E.length, w = []; A--; )
          w[A] = _(E[A]);
        return w;
      }
      function L(E, _) {
        var A = E.split("@"), w = "";
        A.length > 1 && (w = A[0] + "@", E = A[1]), E = E.replace(S, ".");
        var k = E.split("."), V = R(k, _).join(".");
        return w + V;
      }
      function U(E) {
        for (var _ = [], A = 0, w = E.length, k, V; A < w; )
          k = E.charCodeAt(A++), k >= 55296 && k <= 56319 && A < w ? (V = E.charCodeAt(A++), (V & 64512) == 56320 ? _.push(((k & 1023) << 10) + (V & 1023) + 65536) : (_.push(k), A--)) : _.push(k);
        return _;
      }
      function N(E) {
        return R(E, function(_) {
          var A = "";
          return _ > 65535 && (_ -= 65536, A += b(_ >>> 10 & 1023 | 55296), _ = 56320 | _ & 1023), A += b(_), A;
        }).join("");
      }
      function G(E) {
        return E - 48 < 10 ? E - 22 : E - 65 < 26 ? E - 65 : E - 97 < 26 ? E - 97 : h;
      }
      function z(E, _) {
        return E + 22 + 75 * (E < 26) - ((_ != 0) << 5);
      }
      function X(E, _, A) {
        var w = 0;
        for (E = A ? y(E / f) : E >> 1, E += y(E / _); E > D * u >> 1; w += h)
          E = y(E / D);
        return y(w + (D + 1) * E / (E + c));
      }
      function T(E) {
        var _ = [], A = E.length, w, k = 0, V = v, Y = p, W, $, J, j, Q, tt, q, Z, et;
        for (W = E.lastIndexOf(m), W < 0 && (W = 0), $ = 0; $ < W; ++$)
          E.charCodeAt($) >= 128 && B("not-basic"), _.push(E.charCodeAt($));
        for (J = W > 0 ? W + 1 : 0; J < A; ) {
          for (j = k, Q = 1, tt = h; J >= A && B("invalid-input"), q = G(E.charCodeAt(J++)), (q >= h || q > y((o - k) / Q)) && B("overflow"), k += q * Q, Z = tt <= Y ? l : tt >= Y + u ? u : tt - Y, !(q < Z); tt += h)
            et = h - Z, Q > y(o / et) && B("overflow"), Q *= et;
          w = _.length + 1, Y = X(k - j, w, j == 0), y(k / w) > o - V && B("overflow"), V += y(k / w), k %= w, _.splice(k++, 0, V);
        }
        return N(_);
      }
      function M(E) {
        var _, A, w, k, V, Y, W, $, J, j, Q, tt = [], q, Z, et, rt;
        for (E = U(E), q = E.length, _ = v, A = 0, V = p, Y = 0; Y < q; ++Y)
          Q = E[Y], Q < 128 && tt.push(b(Q));
        for (w = k = tt.length, k && tt.push(m); w < q; ) {
          for (W = o, Y = 0; Y < q; ++Y)
            Q = E[Y], Q >= _ && Q < W && (W = Q);
          for (Z = w + 1, W - _ > y((o - A) / Z) && B("overflow"), A += (W - _) * Z, _ = W, Y = 0; Y < q; ++Y)
            if (Q = E[Y], Q < _ && ++A > o && B("overflow"), Q == _) {
              for ($ = A, J = h; j = J <= V ? l : J >= V + u ? u : J - V, !($ < j); J += h)
                rt = $ - j, et = h - j, tt.push(
                  b(z(j + rt % et, 0))
                ), $ = y(rt / et);
              tt.push(b(z($, 0))), V = X(A, Z, w == k), A = 0, ++w;
            }
          ++A, ++_;
        }
        return tt.join("");
      }
      function P(E) {
        return L(E, function(_) {
          return d.test(_) ? T(_.slice(4).toLowerCase()) : _;
        });
      }
      function O(E) {
        return L(E, function(_) {
          return x.test(_) ? "xn--" + M(_) : _;
        });
      }
      if (a = {
        /**
         * A string representing the current Punycode.js version number.
         * @memberOf punycode
         * @type String
         */
        version: "1.4.1",
        /**
         * An object of methods to convert from JavaScript's internal character
         * representation (UCS-2) to Unicode code points, and back.
         * @see <https://mathiasbynens.be/notes/javascript-encoding>
         * @memberOf punycode
         * @type Object
         */
        ucs2: {
          decode: U,
          encode: N
        },
        decode: T,
        encode: M,
        toASCII: O,
        toUnicode: P
      }, r && n)
        if (i.exports == r)
          n.exports = a;
        else
          for (g in a)
            a.hasOwnProperty(g) && (r[g] = a[g]);
      else
        e.punycode = a;
    })(Mf);
  })(li, li.exports)), li.exports;
}
var Kn, nh;
function qr() {
  return nh || (nh = 1, Kn = TypeError), Kn;
}
const Af = {}, If = /* @__PURE__ */ Object.freeze(/* @__PURE__ */ Object.defineProperty({
  __proto__: null,
  default: Af
}, Symbol.toStringTag, { value: "Module" })), Rf = /* @__PURE__ */ ff(If);
var Jn, sh;
function Of() {
  if (sh) return Jn;
  sh = 1;
  var i = Array.prototype.join;
  return Jn = i.call([
    "00.v,02n.w,0gw.33,07n.6,07b.18,01.0,01.1,01.1,01.0,01k.5,0a.a,01.0,01a.k,0g.0,02t.7,01.5,02.1,01.3,",
    "0x.0,01.0,0u.q,02j.a,01m.8,09.0,0o.3,01.8,01.2,01.4,017.2,01g.1,05.8,016.1k,01j.0,01.0,04.7,04.0,",
    "03.6,0a.1,0t.0,01m.0,04.3,08.0,0k.1,0q.0,02.1,01l.0,04.1,04.1,02.2,03.0,0u.1,03.0,0b.1,01l.0,04.4,",
    "01.1,04.0,0k.1,0m.5,01.0,01m.0,02.0,01.3,08.0,07.1,0b.1,0u.0,01p.0,0c.0,01e.0,03.0,01j.0,01.2,05.2,",
    "01.3,07.1,0b.1,0t.0,01m.0,02.0,06.0,05.1,0k.1,0s.1,01l.1,04.3,08.0,0k.1,0t.0,020.0,07.2,01.0,02i.0,",
    "02.6,0c.7,02q.0,02.8,0b.6,021.1,0r.0,01.0,01.0,01j.d,01.4,01.1,05.a,01.z,09.0,02u.3,01.5,01.1,02.1,",
    "0p.1,04.2,0g.3,0d.0,02.1,06.0,0f.0,22q.2n,0e5.2,0qa.2,0t.1,0u.1,0u.1,01s.1,01.6,08.0,02.a,09.0,",
    "019.4,039.1,0y.0,03a.2,04.1,09.0,06.2,063.1,02.0,01m.0,01.6,01.0,01.0,02.7,06.9,02.0,01c.19,02.b,",
    "0k.3,01c.0,01.4,01.0,05.0,014.8,0c.1,0w.3,02.1,01.2,01k.0,01.1,03.0,01.2,01m.7,02.1,048.2,01.c,01.6,",
    "04.0,06.0,03.1,05i.1r,0ej.4,0q.4,01d.4,01.9,02o.w,2fd.1,2d.1,25a.3,23.0,22.0,2eh.1,2l.1,2q.7,2g.b,",
    "217.0,2a.5,23.0,2d.0,28.1,2h.1,25.1,28.0,25.0,2l.0,27.1,21.0,24.0,22.0,27.0,24.1,2s.0,2z.0,21.0,",
    "24.2,21.0,21p.2,2o.0,2e.0,2nv.1,21f.0,24.0,0bd.2,03x.0,02o.v,23k.p,21.2g,2c.5x,2q.26,22.2d,22.2u,",
    "25.16,21.2l,21.2d,29.1b,21.13,28.mkc,23.1i,0bs.3,01.9,0w.1,028.1,07k.0,03.0,04.0,0p.1,05.0,047.1,",
    "0q.h,0d.0,012.7,0p.a,2e.s,03.2,01c.0,02.3,02.1,013.0,01v.5,02.1,02.1,0c.0,08.0,01b.0,01f.0,01.2,",
    "02.1,05.1,01.0,016.1,08.0,06m.0,02.0,04.0,2i.8mb,26l8.e7,0u.0,0kh.f,20.9,06.f,20.y,21.i,21.3,043.0,",
    "21.2n,23j.6,0i.2,0e9.0,06a.0,045.4,01ae.2,01.1,05.3,014.2,04.0,04l.1,0fx.3,01t.4,08t.1,025.5,01y.a,",
    "01d.3,03f.0,01i.e,015.0,02.1,0a.2,01d.3,02.1,02.0,04.0,0a.0,01e.2,010.4,01.7,01q.0,0c.1,01g.8,0a.3,",
    "02.0,02n.2,02.0,01.1,06.0,02.0,04d.0,03.7,0l.1,01l.1,03.0,011.6,03.4,01y.5,0d.0,01.0,01.0,0e.1,",
    "02d.7,02.2,01.0,0n.0,02c.5,01.0,04.1,01.1,06m.3,06.1,01.1,0r.1,02d.7,02.0,01.1,02y.0,01.0,02.5,01.0,",
    "02t.0,01.0,02.3,01.4,077.8,01.1,074.1,01.0,04.0,040.3,02.1,04.0,0w.9,014.5,02.3,08.0,09.5,02.2,",
    "01a.c,01.1,05i.0,01.2,01.0,05l.6,01.5,01.0,02a.l,02.6,01.1,01.1,03e.5,03.0,01.1,01.6,01.0,020.1,",
    "03.0,01.0,09n.1,0b.1,01g.4,05.0,01.0,0n.0,0445.g,06.e,08ug.b,03.2,01xc.4,01n.6,0t4.0,01r.3,225.4,",
    "2b.6,29.5p1,215.v,22p.36,26pp.3,21.6,21.1,21.82,2f.0,2t.2,22.0,2e.3,28.az,01wh.1,01.3,03mk.19,02.m,",
    "2ev.1,30.4,02.2,09.f,02.6,0u.3,2d.1,30.3,03l.2,257.2e,29.m,01ah.1i,04.1d,08.0,0e.0,0m.4,01.e,011s.6,",
    "01.g,02.6,01.1,01.4,02s.0,04g.6,0af.0,01p.3,0e4.3,072.1,06r.0,02.0,07.1,05.0,0d6.6,031.6,21bt.0,",
    "25m.0,25a.0,22.9,223.s,2d.17,24.8,27.1,2e.5,24a.w,2c.8,21.1x,21.l,2c.16,24.4,2c.g,23.0,23.1y,21.0,",
    "21.56,22.1q,2d.3,21.n,2i.0,2q.1,2d.0,22e.2c,21c.1x,26.0,23.2,22.3,23.3,2b.1,27.8,26b.b,24.0,27v.1a,",
    "21.9,21.54,234.c,23.a,23.1k,21.0,24.f,22.b,24.9,2zr.1ekd,22.1ekd,0e1oj.0,0u.2n,03k.6n"
  ], ""), Jn;
}
var Qn, ah;
function Df() {
  if (ah) return Qn;
  ah = 1;
  for (var i = String.prototype.charCodeAt, t = String.prototype.indexOf, e = String.prototype.normalize, r = String.prototype.slice, n = String.prototype.split, s = Math.floor, a = parseInt, o = /* @__PURE__ */ Of(), h = [], l = [], u = [], c = n.call(o, ","), f = -1, p = 0; p < c.length; p++) {
    var v = t.call(c[p], ".");
    h[p] = f + 1 + a(r.call(c[p], 1, v), 36), f = h[p] + a(r.call(c[p], v + 1), 36), l[p] = f, u[p] = Number(r.call(c[p], 0, 1));
  }
  function m(x) {
    for (var S = 0, C = h.length - 1; S <= C; ) {
      var D = s((S + C) / 2);
      if (x < h[D])
        C = D - 1;
      else if (x > l[D])
        S = D + 1;
      else
        return u[D];
    }
    return 1;
  }
  function d(x) {
    for (var S = 0, C = 0; C < x.length; C++) {
      var D = i.call(x, C);
      if (D >= 55296 && D <= 56319 && C + 1 < x.length) {
        var y = i.call(x, C + 1);
        y >= 56320 && y <= 57343 && (D = (D - 55296) * 1024 + (y - 56320) + 65536, C += 1);
      }
      S += m(D);
    }
    return S;
  }
  return Qn = function(S) {
    for (var C = 0, D = 0; D < S.length; D++) {
      var y = i.call(S, D);
      if (y >= 127) {
        var b = r.call(S, D);
        return C + d(e ? e.call(b, "NFC") : b);
      }
      C += y >= 32 ? 1 : 0;
    }
    return C;
  }, Qn;
}
var ts, oh;
function In() {
  if (oh) return ts;
  oh = 1;
  var i = typeof Map == "function" && Map.prototype, t = Object.getOwnPropertyDescriptor && i ? Object.getOwnPropertyDescriptor(Map.prototype, "size") : null, e = i && t && typeof t.get == "function" ? t.get : null, r = i && Map.prototype.forEach, n = i && Map.prototype.entries, s = typeof Set == "function" && Set.prototype, a = Object.getOwnPropertyDescriptor && s ? Object.getOwnPropertyDescriptor(Set.prototype, "size") : null, o = s && a && typeof a.get == "function" ? a.get : null, h = s && Set.prototype.forEach, l = s && Set.prototype.values, u = typeof WeakMap == "function" && WeakMap.prototype, c = u ? WeakMap.prototype.has : null, f = typeof WeakSet == "function" && WeakSet.prototype, p = f ? WeakSet.prototype.has : null, v = typeof WeakRef == "function" && WeakRef.prototype, m = v ? WeakRef.prototype.deref : null, d = Boolean.prototype.valueOf, x = Object.prototype.toString, S = Function.prototype.toString, C = String.prototype.match, D = String.prototype.slice, y = String.prototype.replace, b = String.prototype.toUpperCase, g = String.prototype.toLowerCase, B = RegExp.prototype.test, R = Array.prototype.concat, L = Array.prototype.join, U = Array.prototype.slice, N = Math.floor, G = Math.max, z = Math.min, X = Math.round, T = Math.sqrt, M = typeof BigInt == "function" ? BigInt.prototype.valueOf : null, P = Object.getOwnPropertySymbols, O = typeof Symbol == "function" && typeof Symbol.iterator == "symbol" ? Symbol.prototype.toString : null, E = typeof Symbol == "function" && typeof Symbol.iterator == "object", _ = typeof Symbol == "function" && Symbol.toStringTag && (E ? typeof Symbol.toStringTag == "object" : typeof Symbol.toStringTag == "symbol") ? Symbol.toStringTag : null, A = Object.prototype.propertyIsEnumerable, w = (typeof Reflect == "function" ? Reflect.getPrototypeOf : Object.getPrototypeOf) || ([].__proto__ === Array.prototype ? function(I) {
    return I.__proto__;
  } : null), k = n && w ? w(n.call(/* @__PURE__ */ new Map())).next : null, V = l && w ? w(l.call(/* @__PURE__ */ new Set())).next : null, Y = typeof Uint8Array == "function" && w ? w(Uint8Array.prototype) : null, W = Y && _ ? Un(Y, _) : null, $ = Y ? Un(Y, "length") : null, J = /^\[object (?:Int8|Uint8|Uint8Clamped|Int16|Uint16|Int32|Uint32|Float16|Float32|Float64|BigInt64|BigUint64)Array\]$/, j = { __proto__: null };
  if (!$)
    for (var Q = [
      typeof Int8Array == "function" && Int8Array,
      typeof Uint8Array == "function" && Uint8Array,
      typeof Uint8ClampedArray == "function" && Uint8ClampedArray,
      typeof Int16Array == "function" && Int16Array,
      typeof Uint16Array == "function" && Uint16Array,
      typeof Int32Array == "function" && Int32Array,
      typeof Uint32Array == "function" && Uint32Array,
      typeof Float32Array == "function" && Float32Array,
      typeof Float64Array == "function" && Float64Array
    ], tt = 0; tt < Q.length; tt++) {
      var q = Q[tt], Z = q && Un(q.prototype, "length");
      Z && (j[he(new q(0))] = Z);
    }
  function et(I, F) {
    if (I === 1 / 0 || I === -1 / 0 || I !== I || I && I > -1e3 && I < 1e3 || B.call(/e/, F))
      return F;
    var at = /[0-9](?=(?:[0-9]{3})+(?![0-9]))/g;
    if (typeof I == "number") {
      var ct = I < 0 ? -N(-I) : N(I);
      if (ct !== I) {
        var dt = String(ct), Rt = D.call(F, dt.length + 1);
        return y.call(dt, at, "$&_") + "." + y.call(y.call(Rt, /([0-9]{3})/g, "$&_"), /_$/, "");
      }
    }
    return y.call(F, at, "$&_");
  }
  var rt = Rf, st = /* @__PURE__ */ Df(), wt = rt.custom, qt = Do(wt) ? wt : null, Kt = {
    __proto__: null,
    double: '"',
    single: "'"
  }, $t = {
    __proto__: null,
    double: /(["\\])/g,
    single: /(['\\])/g
  };
  ts = function I(F, at, ct, dt, Rt) {
    var nt = at || {};
    if (Jt(nt, "quoteStyle") && !Jt(Kt, nt.quoteStyle))
      throw new TypeError('option "quoteStyle" must be "single" or "double"');
    if (Jt(nt, "maxStringLength") && (typeof nt.maxStringLength == "number" ? nt.maxStringLength < 0 && nt.maxStringLength !== 1 / 0 : nt.maxStringLength !== null))
      throw new TypeError('option "maxStringLength", if provided, must be a non-negative integer, Infinity, or `null`');
    if (Jt(nt, "maxCollectionLength") && nt.maxCollectionLength !== null && nt.maxCollectionLength !== 1 / 0 && !(typeof nt.maxCollectionLength == "number" && nt.maxCollectionLength >= 0 && N(nt.maxCollectionLength) === nt.maxCollectionLength))
      throw new TypeError('option "maxCollectionLength", if provided, must be a non-negative integer, Infinity, or `null`');
    var mt = typeof nt.maxCollectionLength == "number" ? nt.maxCollectionLength : 1 / 0, Gt = Jt(nt, "customInspect") ? nt.customInspect : !0;
    if (typeof Gt != "boolean" && Gt !== "symbol")
      throw new TypeError("option \"customInspect\", if provided, must be `true`, `false`, or `'symbol'`");
    if (Jt(nt, "indent") && nt.indent !== null && nt.indent !== "	" && !(parseInt(nt.indent, 10) === nt.indent && nt.indent > 0))
      throw new TypeError('option "indent" must be "\\t", an integer > 0, or `null`');
    if (Jt(nt, "numericSeparator") && typeof nt.numericSeparator != "boolean")
      throw new TypeError('option "numericSeparator", if provided, must be `true` or `false`');
    var Ht = nt.numericSeparator;
    if (Jt(nt, "multilineStrings") && typeof nt.multilineStrings != "boolean")
      throw new TypeError('option "multilineStrings", if provided, must be `true` or `false`');
    var xe = Jt(nt, "breakLength");
    if (xe && nt.breakLength !== 1 / 0 && (typeof nt.breakLength != "number" || nt.breakLength < 0 || parseInt(nt.breakLength, 10) !== nt.breakLength))
      throw new TypeError('option "breakLength", if provided, must be a non-negative integer or `Infinity`');
    if (typeof F > "u")
      return "undefined";
    if (F === null)
      return "null";
    if (typeof F == "boolean")
      return F ? "true" : "false";
    if (typeof F == "string")
      return Fo(F, nt);
    if (typeof F == "number") {
      if (F === 0)
        return 1 / 0 / F > 0 ? "0" : "-0";
      var Fe = String(F);
      return Ht ? et(F, Fe) : Fe;
    }
    if (typeof F == "bigint") {
      var Lt = String(F) + "n";
      return Ht ? et(F, Lt) : Lt;
    }
    var zt = typeof nt.depth > "u" ? 5 : nt.depth;
    if (typeof ct > "u" && (ct = 0), ct >= zt && zt > 0 && typeof F == "object")
      return Nn(F) ? "[Array]" : "[Object]";
    var le = Wc(xe && (typeof nt.indent > "u" || nt.indent === null) ? { indent: 2 } : nt, ct), Et = xe ? {
      breakLength: nt.breakLength,
      depth: ct,
      indent: le,
      maxCollectionLength: mt,
      state: Rt || { currentDepth: ct }
    } : null;
    if (typeof dt > "u")
      dt = [];
    else if (kn(dt, F) >= 0)
      return "[Circular]";
    function Nt(Se, Dr, ef) {
      var Bi = dt;
      if (Dr && (Bi = U.call(dt), Bi.push(Dr)), ef && !Et) {
        var Hn = {
          depth: nt.depth
        };
        return Jt(nt, "quoteStyle") && (Hn.quoteStyle = nt.quoteStyle), Jt(nt, "maxCollectionLength") && (Hn.maxCollectionLength = nt.maxCollectionLength), I(Se, Hn, ct + 1, Bi);
      }
      return I(Se, nt, ct + 1, Bi, Et ? Et.state : Rt);
    }
    function ue() {
      if (Et) {
        var Se = Et.state.currentDepth;
        return Et.state.currentDepth = ct, Se;
      }
      return null;
    }
    function be(Se, Dr) {
      Et && Se.length === 0 && (Et.state.currentDepth = Dr);
    }
    if (typeof F == "function" && !Oo(F)) {
      var Le = Nc(F), Kr = ue(), re = Ii(F, Nt);
      return be(re, Kr), Et && re.length > 0 ? Ir(re, Ar("{", "}", "[Function" + (Le ? ": " + Le : " (anonymous)") + "]", " "), Et) : "[Function" + (Le ? ": " + Le : " (anonymous)") + "]" + (re.length > 0 ? " { " + L.call(re, ", ") + " }" : "");
    }
    if (Do(F)) {
      var Ri = E ? y.call(String(F), /^(Symbol\(.*\))_[^)]*$/, "$1") : O.call(F);
      return typeof F == "object" && !E ? Zr(Ri) : Ri;
    }
    if (Hc(F)) {
      for (var Be = "<" + g.call(String(F.nodeName)), Yt = F.attributes || [], Rr = 0; Rr < Yt.length; Rr++)
        Be += " " + Yt[Rr].name + "=" + ye(De(Yt[Rr].value), "double", nt);
      return Be += ">", F.childNodes && F.childNodes.length && (Be += "..."), Be += "</" + g.call(String(F.nodeName)) + ">", Be;
    }
    if (Nn(F)) {
      if (F.length === 0)
        return "[]";
      ue();
      var Oi = Ii(F, Nt, mt);
      return Et ? Ir(Oi, Ar("[", "]", "", " "), Et, F) : le && !No(Oi) ? "[" + Ai(Oi, le) + "]" : "[ " + L.call(Oi, ", ") + " ]";
    }
    if (Ac(F)) {
      var qc = ue(), Or = Ii(F, Nt);
      return !("cause" in Error.prototype) && "cause" in F && !A.call(F, "cause") && (Or = R.call(["[cause]: " + Nt(F.cause)], Or)), be(Or, qc), Or.length === 0 ? "[" + String(F) + "]" : Et ? Ir(Or, Ar("{ [" + String(F) + "]", "}", "", " "), Et) : "{ [" + String(F) + "] " + L.call(Or, ", ") + " }";
    }
    if (typeof F == "object" && Gt) {
      if (qt && typeof F[qt] == "function" && rt)
        return rt(F, { depth: zt - ct });
      if (Gt !== "symbol" && typeof F.inspect == "function")
        return F.inspect();
    }
    if (Uc(F)) {
      var Te = [], $c = ue();
      if (k && mt < e.call(F))
        for (var Zc = n.call(F), Xn; Te.length < mt && !(Xn = k.call(Zc)).done; )
          Te.push(Nt(Xn.value[0], F, !0) + " => " + Nt(Xn.value[1], F));
      else r && r.call(F, function(Se, Dr) {
        Te.length < mt && Te.push(Nt(Dr, F, !0) + " => " + Nt(Se, F));
      });
      var Di = e.call(F);
      return mt !== 1 / 0 && Di > Te.length && Te.push(Ci(Di - Te.length)), be(Te, $c), Et ? Ir(Te, Ar("Map (" + Di + ") {", "}", "", ""), Et) : Lo("Map", Di, Te, le);
    }
    if (Xc(F)) {
      var Ee = [], Kc = ue();
      if (V && mt < o.call(F))
        for (var Jc = l.call(F), Uo; Ee.length < mt && !(Uo = V.call(Jc)).done; )
          Ee.push(Nt(Uo.value, F));
      else h && h.call(F, function(Se) {
        Ee.length < mt && Ee.push(Nt(Se, F));
      });
      var Fi = o.call(F);
      return mt !== 1 / 0 && Fi > Ee.length && Ee.push(Ci(Fi - Ee.length)), be(Ee, Kc), Et ? Ir(Ee, Ar("Set (" + Fi + ") {", "}", "", ""), Et) : Lo("Set", Fi, Ee, le);
    }
    if (kc(F))
      return Gn("WeakMap");
    if (Vc(F))
      return Gn("WeakSet");
    if (Gc(F))
      return Gn("WeakRef");
    if (Rc(F))
      return Zr(Nt(Number(F)));
    if (Dc(F))
      return Zr(Nt(M.call(F)));
    if (Oc(F))
      return Zr(d.call(F));
    if (Ic(F))
      return Zr(Nt(String(F)));
    if (typeof window < "u" && F === window)
      return "{ [object Window] }";
    if (typeof globalThis < "u" && F === globalThis || typeof mn < "u" && F === mn)
      return "{ [object globalThis] }";
    if (!Cc(F) && !Oo(F)) {
      var Qc = ue(), Jr = Ii(F, Nt, mt);
      be(Jr, Qc);
      var ko = w ? w(F) === Object.prototype : F instanceof Object || F.constructor === Object, Vn = (w ? w(F) === null : !(F instanceof Object)) ? "null prototype" : "", Go = !ko && _ && Object(F) === F && _ in F ? D.call(he(F), 8, -1) : Vn ? "Object" : "", tf = ko || typeof F.constructor != "function" ? "" : F.constructor.name ? F.constructor.name + " " : "", Li = tf + (Go || Vn ? "[" + L.call(R.call([], Go || [], Vn || []), ": ") + "] " : "");
      return Jr.length === 0 ? Li + "{}" : Et ? Ir(Jr, Ar(Li + "{", "}", "", " "), Et) : le ? Li + "{" + Ai(Jr, le) + "}" : Li + "{ " + L.call(Jr, ", ") + " }";
    }
    return String(F);
  };
  function ye(I, F, at) {
    var ct = at.quoteStyle || F, dt = Kt[ct];
    return dt + I + dt;
  }
  function De(I) {
    return y.call(String(I), /"/g, "&quot;");
  }
  function jt(I) {
    return !_ || !(typeof I == "object" && (_ in I || typeof I[_] < "u"));
  }
  function Nn(I) {
    return he(I) === "[object Array]" && jt(I);
  }
  function Cc(I) {
    return he(I) === "[object Date]" && jt(I);
  }
  function Oo(I) {
    return he(I) === "[object RegExp]" && jt(I);
  }
  function Ac(I) {
    return he(I) === "[object Error]" && jt(I);
  }
  function Ic(I) {
    return he(I) === "[object String]" && jt(I);
  }
  function Rc(I) {
    return he(I) === "[object Number]" && jt(I);
  }
  function Oc(I) {
    return he(I) === "[object Boolean]" && jt(I);
  }
  function Do(I) {
    if (E)
      return I && typeof I == "object" && I instanceof Symbol;
    if (typeof I == "symbol")
      return !0;
    if (!I || typeof I != "object" || !O)
      return !1;
    try {
      return O.call(I), !0;
    } catch {
    }
    return !1;
  }
  function Dc(I) {
    if (!I || typeof I != "object" || !M)
      return !1;
    try {
      return M.call(I), !0;
    } catch {
    }
    return !1;
  }
  var Fc = Object.prototype.hasOwnProperty || function(I) {
    return I in this;
  };
  function Jt(I, F) {
    return Fc.call(I, F);
  }
  function he(I) {
    return x.call(I);
  }
  function Lc(I) {
    return W ? !!W.call(I) : !_ && B.call(J, he(I));
  }
  function Bc(I) {
    if ($)
      return $.call(I);
    var F = j[he(I)];
    return F ? F.call(I) : I.length;
  }
  function Un(I, F) {
    var at = Object.getOwnPropertyDescriptor ? Object.getOwnPropertyDescriptor(I, F) : null;
    return at && typeof at.get == "function" ? at.get : null;
  }
  function Ci(I) {
    return "... " + I + " more item" + (I > 1 ? "s" : "");
  }
  function Nc(I) {
    if (I.name)
      return I.name;
    var F = C.call(S.call(I), /^function\s*([\w$]+)/);
    return F ? F[1] : null;
  }
  function kn(I, F) {
    if (I.indexOf)
      return I.indexOf(F);
    for (var at = 0, ct = I.length; at < ct; at++)
      if (I[at] === F)
        return at;
    return -1;
  }
  function Uc(I) {
    if (!e || !I || typeof I != "object")
      return !1;
    try {
      e.call(I);
      try {
        o.call(I);
      } catch {
        return !0;
      }
      return I instanceof Map;
    } catch {
    }
    return !1;
  }
  function kc(I) {
    if (!c || !I || typeof I != "object")
      return !1;
    try {
      c.call(I, c);
      try {
        p.call(I, p);
      } catch {
        return !0;
      }
      return I instanceof WeakMap;
    } catch {
    }
    return !1;
  }
  function Gc(I) {
    if (!m || !I || typeof I != "object")
      return !1;
    try {
      return m.call(I), !0;
    } catch {
    }
    return !1;
  }
  function Xc(I) {
    if (!o || !I || typeof I != "object")
      return !1;
    try {
      o.call(I);
      try {
        e.call(I);
      } catch {
        return !0;
      }
      return I instanceof Set;
    } catch {
    }
    return !1;
  }
  function Vc(I) {
    if (!p || !I || typeof I != "object")
      return !1;
    try {
      p.call(I, p);
      try {
        c.call(I, c);
      } catch {
        return !0;
      }
      return I instanceof WeakSet;
    } catch {
    }
    return !1;
  }
  function Hc(I) {
    return !I || typeof I != "object" ? !1 : typeof HTMLElement < "u" && I instanceof HTMLElement ? !0 : typeof I.nodeName == "string" && typeof I.getAttribute == "function";
  }
  function Fo(I, F) {
    if (I.length > F.maxStringLength) {
      var at = I.length - F.maxStringLength, ct = "... " + at + " more character" + (at > 1 ? "s" : "");
      return Fo(D.call(I, 0, F.maxStringLength), F) + ct;
    }
    var dt = $t[F.quoteStyle || "single"];
    dt.lastIndex = 0;
    var Rt = y.call(y.call(I, dt, "\\$1"), F.multilineStrings ? /[\x00-\x09\x0b-\x1f]/g : /[\x00-\x1f]/g, jc);
    return ye(Rt, "single", F);
  }
  function jc(I) {
    var F = I.charCodeAt(0), at = {
      8: "b",
      9: "t",
      10: "n",
      12: "f",
      13: "r"
    }[F];
    return at ? "\\" + at : "\\x" + (F < 16 ? "0" : "") + b.call(F.toString(16));
  }
  function Zr(I) {
    return "Object(" + I + ")";
  }
  function Gn(I) {
    return I + " { ? }";
  }
  function Lo(I, F, at, ct) {
    var dt = ct ? Ai(at, ct) : L.call(at, ", ");
    return I + " (" + F + ") {" + dt + "}";
  }
  function zc(I, F, at) {
    if (at === 1 / 0)
      return No(I);
    var ct = I.length + F;
    if (ct + I.length > at)
      return !1;
    for (var dt = 0; dt < I.length; dt++)
      if (ct += I[dt].length, ct > at)
        return !1;
    return !0;
  }
  function Bo(I, F, at) {
    var ct = F > I.length ? L.call(Array(F - I.length + 1), " ") : "";
    return at ? ct + I : I + ct;
  }
  function Yc(I, F, at) {
    var ct = 2, dt = 0, Rt = 0, nt = I.length;
    F.maxCollectionLength < I.length && (nt -= 1);
    for (var mt = [], Gt = 0; Gt < nt; Gt++)
      mt[Gt] = st(I[Gt]), dt += mt[Gt] + ct, Rt < mt[Gt] && (Rt = mt[Gt]);
    var Ht = Rt + ct, xe = F.indent.prev.length;
    if (Ht * 3 + xe >= F.breakLength || dt / Ht <= 5 && Rt > 6)
      return I;
    var Fe = T(Ht - dt / I.length), Lt = G(Ht - 3 - Fe, 1), zt = z(
      X(T(2.5 * Lt * nt) / Lt),
      N((F.breakLength - xe) / Ht),
      12,
      // `compact` * 4
      15
    );
    if (zt <= 1)
      return I;
    for (var le = [], Et = 0; Et < zt; Et++) {
      for (var Nt = 0, ue = Et; ue < I.length; ue += zt)
        mt[ue] > Nt && (Nt = mt[ue]);
      le[Et] = Nt + ct;
    }
    for (var be = !0, Le = 0; Le < I.length && be; Le++)
      be = typeof at[Le] == "number" || typeof at[Le] == "bigint";
    for (var Kr = [], re = 0; re < nt; re += zt) {
      for (var Ri = z(re + zt, nt), Be = "", Yt = re; Yt < Ri - 1; Yt++)
        Be += Bo(I[Yt] + ", ", le[Yt - re] + (I[Yt].length - mt[Yt]), be);
      var Rr = le[Yt - re] + (I[Yt].length - mt[Yt]) - ct;
      Be += be ? Bo(I[Yt], Rr, !0) : I[Yt], Kr.push(Be);
    }
    return nt < I.length && Kr.push(I[nt]), Kr;
  }
  function Ar(I, F, at, ct) {
    return [
      I,
      F,
      at,
      ct
    ];
  }
  function Ir(I, F, at, ct) {
    var dt = ct && I.length > 6 ? Yc(I, at, ct) : I, Rt = F[2] ? F[2] + " " : "";
    if (at.state.currentDepth - at.depth < 3 && dt.length === I.length) {
      var nt = dt.length + at.indent.prev.length + F[0].length + F[2].length + 10;
      if (zc(dt, nt, at.breakLength)) {
        var mt = L.call(dt, ", ");
        if (kn(mt, `
`) < 0)
          return Rt + F[0] + F[3] + mt + F[3] + F[1];
      }
    }
    return Rt + F[0] + Ai(dt, at.indent) + F[1];
  }
  function No(I) {
    for (var F = 0; F < I.length; F++)
      if (kn(I[F], `
`) >= 0)
        return !1;
    return !0;
  }
  function Wc(I, F) {
    var at;
    if (I.indent === "	")
      at = "	";
    else if (typeof I.indent == "number" && I.indent > 0)
      at = L.call(Array(I.indent + 1), " ");
    else
      return null;
    return {
      base: at,
      prev: L.call(Array(F + 1), at)
    };
  }
  function Ai(I, F) {
    if (I.length === 0)
      return "";
    var at = `
` + F.prev + F.base;
    return at + L.call(I, "," + at) + `
` + F.prev;
  }
  function Ii(I, F, at) {
    var ct = Nn(I), dt = typeof at == "number" ? at : 1 / 0, Rt = !ct && dt !== 1 / 0 && Lc(I) ? Bc(I) : null;
    (typeof Rt != "number" || Rt <= dt) && (Rt = null);
    var nt = [];
    if (ct) {
      nt.length = I.length < dt ? I.length : dt;
      for (var mt = 0; mt < I.length && mt < dt; mt++)
        nt[mt] = Jt(I, mt) ? F(I[mt], I) : "";
      I.length > dt && nt.push(Ci(I.length - dt));
    } else if (Rt !== null) {
      for (var Gt = 0; Gt < dt; Gt++)
        nt.push(Gt + ": " + F(I[Gt], I));
      nt.push(Ci(Rt - dt));
    }
    var Ht = typeof P == "function" ? P(I) : [], xe;
    if (E) {
      xe = {};
      for (var Fe = 0; Fe < Ht.length; Fe++)
        xe["$" + Ht[Fe]] = Ht[Fe];
    }
    for (var Lt in I)
      Jt(I, Lt) && (ct && String(Number(Lt)) === Lt && Lt < I.length || Rt !== null && String(Number(Lt)) === Lt && Lt < Rt || E && xe["$" + Lt] instanceof Symbol || (B.call(/[^\w$]/, Lt) ? nt.push(F(Lt, I) + ": " + F(I[Lt], I)) : nt.push(Lt + ": " + F(I[Lt], I))));
    if (typeof P == "function")
      for (var zt = 0; zt < Ht.length; zt++)
        A.call(I, Ht[zt]) && nt.push("[" + F(Ht[zt]) + "]: " + F(I[Ht[zt]], I));
    return nt;
  }
  return ts;
}
var es, hh;
function Ff() {
  if (hh) return es;
  hh = 1;
  var i = /* @__PURE__ */ In(), t = /* @__PURE__ */ qr(), e = function(o, h, l) {
    for (var u = o, c; (c = u.next) != null; u = c)
      if (c.key === h)
        return u.next = c.next, l || (c.next = /** @type {NonNullable<typeof list.next>} */
        o.next, o.next = c), c;
  }, r = function(o, h) {
    if (o) {
      var l = e(o, h);
      return l && l.value;
    }
  }, n = function(o, h, l) {
    var u = e(o, h);
    u ? u.value = l : o.next = /** @type {import('./list.d.ts').ListNode<typeof value, typeof key>} */
    {
      // eslint-disable-line no-param-reassign, no-extra-parens
      key: h,
      next: o.next,
      value: l
    };
  }, s = function(o, h) {
    return o ? !!e(o, h) : !1;
  }, a = function(o, h) {
    if (o)
      return e(o, h, !0);
  };
  return es = function() {
    var h, l = {
      assert: function(u) {
        if (!l.has(u))
          throw new t("Side channel does not contain " + i(u));
      },
      delete: function(u) {
        var c = a(h, u);
        return c && h && !h.next && (h = void 0), !!c;
      },
      get: function(u) {
        return r(h, u);
      },
      has: function(u) {
        return s(h, u);
      },
      set: function(u, c) {
        h || (h = {
          next: void 0
        }), n(
          /** @type {NonNullable<typeof $o>} */
          h,
          u,
          c
        );
      }
    };
    return l;
  }, es;
}
var rs, lh;
function vu() {
  return lh || (lh = 1, rs = Object), rs;
}
var is, uh;
function Lf() {
  return uh || (uh = 1, is = Error), is;
}
var ns, ch;
function Bf() {
  return ch || (ch = 1, ns = EvalError), ns;
}
var ss, fh;
function Nf() {
  return fh || (fh = 1, ss = RangeError), ss;
}
var as, dh;
function Uf() {
  return dh || (dh = 1, as = ReferenceError), as;
}
var os, ph;
function kf() {
  return ph || (ph = 1, os = SyntaxError), os;
}
var hs, vh;
function Gf() {
  return vh || (vh = 1, hs = URIError), hs;
}
var ls, mh;
function Xf() {
  return mh || (mh = 1, ls = Math.abs), ls;
}
var us, gh;
function Vf() {
  return gh || (gh = 1, us = Math.floor), us;
}
var cs, _h;
function Hf() {
  return _h || (_h = 1, cs = Math.max), cs;
}
var fs, yh;
function jf() {
  return yh || (yh = 1, fs = Math.min), fs;
}
var ds, xh;
function zf() {
  return xh || (xh = 1, ds = Math.pow), ds;
}
var ps, bh;
function Yf() {
  return bh || (bh = 1, ps = Math.round), ps;
}
var vs, Th;
function Wf() {
  return Th || (Th = 1, vs = Number.isNaN || function(t) {
    return t !== t;
  }), vs;
}
var ms, Eh;
function qf() {
  if (Eh) return ms;
  Eh = 1;
  var i = /* @__PURE__ */ Wf();
  return ms = function(e) {
    return i(e) || e === 0 ? e : e < 0 ? -1 : 1;
  }, ms;
}
var gs, Sh;
function $f() {
  return Sh || (Sh = 1, gs = Object.getOwnPropertyDescriptor), gs;
}
var _s, wh;
function mu() {
  if (wh) return _s;
  wh = 1;
  var i = /* @__PURE__ */ $f();
  if (i)
    try {
      i([], "length");
    } catch {
      i = null;
    }
  return _s = i, _s;
}
var ys, Ph;
function gu() {
  if (Ph) return ys;
  Ph = 1;
  var i = Object.defineProperty || !1;
  if (i)
    try {
      i({}, "a", { value: 1 });
    } catch {
      i = !1;
    }
  return ys = i, ys;
}
var xs, Mh;
function Zf() {
  return Mh || (Mh = 1, xs = function() {
    if (typeof Symbol != "function" || typeof Object.getOwnPropertySymbols != "function")
      return !1;
    if (typeof Symbol.iterator == "symbol")
      return !0;
    var t = {}, e = Symbol("test"), r = Object(e);
    if (typeof e == "string" || Object.prototype.toString.call(e) !== "[object Symbol]" || Object.prototype.toString.call(r) !== "[object Symbol]")
      return !1;
    var n = 42;
    t[e] = n;
    for (var s in t)
      return !1;
    if (typeof Object.keys == "function" && Object.keys(t).length !== 0 || typeof Object.getOwnPropertyNames == "function" && Object.getOwnPropertyNames(t).length !== 0)
      return !1;
    var a = Object.getOwnPropertySymbols(t);
    if (a.length !== 1 || a[0] !== e || !Object.prototype.propertyIsEnumerable.call(t, e))
      return !1;
    if (typeof Object.getOwnPropertyDescriptor == "function") {
      var o = (
        /** @type {PropertyDescriptor} */
        Object.getOwnPropertyDescriptor(t, e)
      );
      if (o.value !== n || o.enumerable !== !0)
        return !1;
    }
    return !0;
  }), xs;
}
var bs, Ch;
function Kf() {
  if (Ch) return bs;
  Ch = 1;
  var i = typeof Symbol < "u" && Symbol, t = Zf();
  return bs = function() {
    return typeof i != "function" || typeof Symbol != "function" || typeof i("foo") != "symbol" || typeof Symbol("bar") != "symbol" ? !1 : t();
  }, bs;
}
var Ts, Ah;
function _u() {
  return Ah || (Ah = 1, Ts = typeof Reflect < "u" && Reflect.getPrototypeOf || null), Ts;
}
var Es, Ih;
function yu() {
  if (Ih) return Es;
  Ih = 1;
  var i = /* @__PURE__ */ vu();
  return Es = i.getPrototypeOf || null, Es;
}
var Ss, Rh;
function Jf() {
  if (Rh) return Ss;
  Rh = 1;
  var i = "Function.prototype.bind called on incompatible ", t = Object.prototype.toString, e = Math.max, r = "[object Function]", n = function(h, l) {
    for (var u = [], c = 0; c < h.length; c += 1)
      u[c] = h[c];
    for (var f = 0; f < l.length; f += 1)
      u[f + h.length] = l[f];
    return u;
  }, s = function(h, l) {
    for (var u = [], c = l, f = 0; c < h.length; c += 1, f += 1)
      u[f] = h[c];
    return u;
  }, a = function(o, h) {
    for (var l = "", u = 0; u < o.length; u += 1)
      l += o[u], u + 1 < o.length && (l += h);
    return l;
  };
  return Ss = function(h) {
    var l = this;
    if (typeof l != "function" || t.apply(l) !== r)
      throw new TypeError(i + l);
    for (var u = s(arguments, 1), c, f = function() {
      if (this instanceof c) {
        var x = l.apply(
          this,
          n(u, arguments)
        );
        return Object(x) === x ? x : this;
      }
      return l.apply(
        h,
        n(u, arguments)
      );
    }, p = e(0, l.length - u.length), v = [], m = 0; m < p; m++)
      v[m] = "$" + m;
    if (c = Function("binder", "return function (" + a(v, ",") + "){ return binder.apply(this,arguments); }")(f), l.prototype) {
      var d = function() {
      };
      d.prototype = l.prototype, c.prototype = new d(), d.prototype = null;
    }
    return c;
  }, Ss;
}
var ws, Oh;
function Rn() {
  if (Oh) return ws;
  Oh = 1;
  var i = Jf();
  return ws = Function.prototype.bind || i, ws;
}
var Ps, Dh;
function ao() {
  return Dh || (Dh = 1, Ps = Function.prototype.call), Ps;
}
var Ms, Fh;
function xu() {
  return Fh || (Fh = 1, Ms = Function.prototype.apply), Ms;
}
var Cs, Lh;
function Qf() {
  return Lh || (Lh = 1, Cs = typeof Reflect < "u" && Reflect && Reflect.apply), Cs;
}
var As, Bh;
function td() {
  if (Bh) return As;
  Bh = 1;
  var i = Rn(), t = xu(), e = ao(), r = Qf();
  return As = r || i.call(e, t), As;
}
var Is, Nh;
function bu() {
  if (Nh) return Is;
  Nh = 1;
  var i = Rn(), t = /* @__PURE__ */ qr(), e = ao(), r = td();
  return Is = function(s) {
    if (s.length < 1 || typeof s[0] != "function")
      throw new t("a function is required");
    return r(i, e, s);
  }, Is;
}
var Rs, Uh;
function ed() {
  if (Uh) return Rs;
  Uh = 1;
  var i = bu(), t = /* @__PURE__ */ mu(), e;
  try {
    e = /** @type {{ __proto__?: typeof Array.prototype }} */
    [].__proto__ === Array.prototype;
  } catch (a) {
    if (!a || typeof a != "object" || !("code" in a) || a.code !== "ERR_PROTO_ACCESS")
      throw a;
  }
  var r = !!e && t && t(
    Object.prototype,
    /** @type {keyof typeof Object.prototype} */
    "__proto__"
  ), n = Object, s = n.getPrototypeOf;
  return Rs = r && typeof r.get == "function" ? i([r.get]) : typeof s == "function" ? (
    /** @type {import('./get')} */
    function(o) {
      return s(o == null ? o : n(o));
    }
  ) : !1, Rs;
}
var Os, kh;
function rd() {
  if (kh) return Os;
  kh = 1;
  var i = _u(), t = yu(), e = /* @__PURE__ */ ed();
  return Os = i ? function(n) {
    return i(n);
  } : t ? function(n) {
    if (!n || typeof n != "object" && typeof n != "function")
      throw new TypeError("getProto: not an object");
    return t(n);
  } : e ? function(n) {
    return e(n);
  } : null, Os;
}
var Ds, Gh;
function id() {
  if (Gh) return Ds;
  Gh = 1;
  var i = Function.prototype.call, t = Object.prototype.hasOwnProperty, e = Rn();
  return Ds = e.call(i, t), Ds;
}
var Fs, Xh;
function oo() {
  if (Xh) return Fs;
  Xh = 1;
  var i, t = /* @__PURE__ */ vu(), e = /* @__PURE__ */ Lf(), r = /* @__PURE__ */ Bf(), n = /* @__PURE__ */ Nf(), s = /* @__PURE__ */ Uf(), a = /* @__PURE__ */ kf(), o = /* @__PURE__ */ qr(), h = /* @__PURE__ */ Gf(), l = /* @__PURE__ */ Xf(), u = /* @__PURE__ */ Vf(), c = /* @__PURE__ */ Hf(), f = /* @__PURE__ */ jf(), p = /* @__PURE__ */ zf(), v = /* @__PURE__ */ Yf(), m = /* @__PURE__ */ qf(), d = Function, x = function(J) {
    try {
      return d('"use strict"; return (' + J + ").constructor;")();
    } catch {
    }
  }, S = /* @__PURE__ */ mu(), C = /* @__PURE__ */ gu(), D = function() {
    throw new o();
  }, y = S ? (function() {
    try {
      return arguments.callee, D;
    } catch {
      try {
        return S(arguments, "callee").get;
      } catch {
        return D;
      }
    }
  })() : D, b = Kf()(), g = rd(), B = yu(), R = _u(), L = xu(), U = ao(), N = {}, G = typeof Uint8Array > "u" || !g ? i : g(Uint8Array), z = {
    __proto__: null,
    "%AggregateError%": typeof AggregateError > "u" ? i : AggregateError,
    "%Array%": Array,
    "%ArrayBuffer%": typeof ArrayBuffer > "u" ? i : ArrayBuffer,
    "%ArrayIteratorPrototype%": b && g ? g([][Symbol.iterator]()) : i,
    "%AsyncFromSyncIteratorPrototype%": i,
    "%AsyncFunction%": N,
    "%AsyncGenerator%": N,
    "%AsyncGeneratorFunction%": N,
    "%AsyncIteratorPrototype%": N,
    "%Atomics%": typeof Atomics > "u" ? i : Atomics,
    "%BigInt%": typeof BigInt > "u" ? i : BigInt,
    "%BigInt64Array%": typeof BigInt64Array > "u" ? i : BigInt64Array,
    "%BigUint64Array%": typeof BigUint64Array > "u" ? i : BigUint64Array,
    "%Boolean%": Boolean,
    "%DataView%": typeof DataView > "u" ? i : DataView,
    "%Date%": Date,
    "%decodeURI%": decodeURI,
    "%decodeURIComponent%": decodeURIComponent,
    "%encodeURI%": encodeURI,
    "%encodeURIComponent%": encodeURIComponent,
    "%Error%": e,
    "%eval%": eval,
    // eslint-disable-line no-eval
    "%EvalError%": r,
    "%Float16Array%": typeof Float16Array > "u" ? i : Float16Array,
    "%Float32Array%": typeof Float32Array > "u" ? i : Float32Array,
    "%Float64Array%": typeof Float64Array > "u" ? i : Float64Array,
    "%FinalizationRegistry%": typeof FinalizationRegistry > "u" ? i : FinalizationRegistry,
    "%Function%": d,
    "%GeneratorFunction%": N,
    "%Int8Array%": typeof Int8Array > "u" ? i : Int8Array,
    "%Int16Array%": typeof Int16Array > "u" ? i : Int16Array,
    "%Int32Array%": typeof Int32Array > "u" ? i : Int32Array,
    "%isFinite%": isFinite,
    "%isNaN%": isNaN,
    "%IteratorPrototype%": b && g ? g(g([][Symbol.iterator]())) : i,
    "%JSON%": typeof JSON == "object" ? JSON : i,
    "%Map%": typeof Map > "u" ? i : Map,
    "%MapIteratorPrototype%": typeof Map > "u" || !b || !g ? i : g((/* @__PURE__ */ new Map())[Symbol.iterator]()),
    "%Math%": Math,
    "%Number%": Number,
    "%Object%": t,
    "%Object.getOwnPropertyDescriptor%": S,
    "%parseFloat%": parseFloat,
    "%parseInt%": parseInt,
    "%Promise%": typeof Promise > "u" ? i : Promise,
    "%Proxy%": typeof Proxy > "u" ? i : Proxy,
    "%RangeError%": n,
    "%ReferenceError%": s,
    "%Reflect%": typeof Reflect > "u" ? i : Reflect,
    "%RegExp%": RegExp,
    "%Set%": typeof Set > "u" ? i : Set,
    "%SetIteratorPrototype%": typeof Set > "u" || !b || !g ? i : g((/* @__PURE__ */ new Set())[Symbol.iterator]()),
    "%SharedArrayBuffer%": typeof SharedArrayBuffer > "u" ? i : SharedArrayBuffer,
    "%String%": String,
    "%StringIteratorPrototype%": b && g ? g(""[Symbol.iterator]()) : i,
    "%Symbol%": b ? Symbol : i,
    "%SyntaxError%": a,
    "%ThrowTypeError%": y,
    "%TypedArray%": G,
    "%TypeError%": o,
    "%Uint8Array%": typeof Uint8Array > "u" ? i : Uint8Array,
    "%Uint8ClampedArray%": typeof Uint8ClampedArray > "u" ? i : Uint8ClampedArray,
    "%Uint16Array%": typeof Uint16Array > "u" ? i : Uint16Array,
    "%Uint32Array%": typeof Uint32Array > "u" ? i : Uint32Array,
    "%URIError%": h,
    "%WeakMap%": typeof WeakMap > "u" ? i : WeakMap,
    "%WeakRef%": typeof WeakRef > "u" ? i : WeakRef,
    "%WeakSet%": typeof WeakSet > "u" ? i : WeakSet,
    "%Function.prototype.call%": U,
    "%Function.prototype.apply%": L,
    "%Object.defineProperty%": C,
    "%Object.getPrototypeOf%": B,
    "%Math.abs%": l,
    "%Math.floor%": u,
    "%Math.max%": c,
    "%Math.min%": f,
    "%Math.pow%": p,
    "%Math.round%": v,
    "%Math.sign%": m,
    "%Reflect.getPrototypeOf%": R
  };
  if (g)
    try {
      null.error;
    } catch (J) {
      var X = g(g(J));
      z["%Error.prototype%"] = X;
    }
  var T = function J(j) {
    var Q;
    if (j === "%AsyncFunction%")
      Q = x("async function () {}");
    else if (j === "%GeneratorFunction%")
      Q = x("function* () {}");
    else if (j === "%AsyncGeneratorFunction%")
      Q = x("async function* () {}");
    else if (j === "%AsyncGenerator%") {
      var tt = J("%AsyncGeneratorFunction%");
      tt && (Q = tt.prototype);
    } else if (j === "%AsyncIteratorPrototype%") {
      var q = J("%AsyncGenerator%");
      q && g && (Q = g(q.prototype));
    }
    return z[j] = Q, Q;
  }, M = {
    __proto__: null,
    "%ArrayBufferPrototype%": ["ArrayBuffer", "prototype"],
    "%ArrayPrototype%": ["Array", "prototype"],
    "%ArrayProto_entries%": ["Array", "prototype", "entries"],
    "%ArrayProto_forEach%": ["Array", "prototype", "forEach"],
    "%ArrayProto_keys%": ["Array", "prototype", "keys"],
    "%ArrayProto_values%": ["Array", "prototype", "values"],
    "%AsyncFunctionPrototype%": ["AsyncFunction", "prototype"],
    "%AsyncGenerator%": ["AsyncGeneratorFunction", "prototype"],
    "%AsyncGeneratorPrototype%": ["AsyncGeneratorFunction", "prototype", "prototype"],
    "%BooleanPrototype%": ["Boolean", "prototype"],
    "%DataViewPrototype%": ["DataView", "prototype"],
    "%DatePrototype%": ["Date", "prototype"],
    "%ErrorPrototype%": ["Error", "prototype"],
    "%EvalErrorPrototype%": ["EvalError", "prototype"],
    "%Float32ArrayPrototype%": ["Float32Array", "prototype"],
    "%Float64ArrayPrototype%": ["Float64Array", "prototype"],
    "%FunctionPrototype%": ["Function", "prototype"],
    "%Generator%": ["GeneratorFunction", "prototype"],
    "%GeneratorPrototype%": ["GeneratorFunction", "prototype", "prototype"],
    "%Int8ArrayPrototype%": ["Int8Array", "prototype"],
    "%Int16ArrayPrototype%": ["Int16Array", "prototype"],
    "%Int32ArrayPrototype%": ["Int32Array", "prototype"],
    "%JSONParse%": ["JSON", "parse"],
    "%JSONStringify%": ["JSON", "stringify"],
    "%MapPrototype%": ["Map", "prototype"],
    "%NumberPrototype%": ["Number", "prototype"],
    "%ObjectPrototype%": ["Object", "prototype"],
    "%ObjProto_toString%": ["Object", "prototype", "toString"],
    "%ObjProto_valueOf%": ["Object", "prototype", "valueOf"],
    "%PromisePrototype%": ["Promise", "prototype"],
    "%PromiseProto_then%": ["Promise", "prototype", "then"],
    "%Promise_all%": ["Promise", "all"],
    "%Promise_reject%": ["Promise", "reject"],
    "%Promise_resolve%": ["Promise", "resolve"],
    "%RangeErrorPrototype%": ["RangeError", "prototype"],
    "%ReferenceErrorPrototype%": ["ReferenceError", "prototype"],
    "%RegExpPrototype%": ["RegExp", "prototype"],
    "%SetPrototype%": ["Set", "prototype"],
    "%SharedArrayBufferPrototype%": ["SharedArrayBuffer", "prototype"],
    "%StringPrototype%": ["String", "prototype"],
    "%SymbolPrototype%": ["Symbol", "prototype"],
    "%SyntaxErrorPrototype%": ["SyntaxError", "prototype"],
    "%TypedArrayPrototype%": ["TypedArray", "prototype"],
    "%TypeErrorPrototype%": ["TypeError", "prototype"],
    "%Uint8ArrayPrototype%": ["Uint8Array", "prototype"],
    "%Uint8ClampedArrayPrototype%": ["Uint8ClampedArray", "prototype"],
    "%Uint16ArrayPrototype%": ["Uint16Array", "prototype"],
    "%Uint32ArrayPrototype%": ["Uint32Array", "prototype"],
    "%URIErrorPrototype%": ["URIError", "prototype"],
    "%WeakMapPrototype%": ["WeakMap", "prototype"],
    "%WeakSetPrototype%": ["WeakSet", "prototype"]
  }, P = Rn(), O = /* @__PURE__ */ id(), E = P.call(U, Array.prototype.concat), _ = P.call(L, Array.prototype.splice), A = P.call(U, String.prototype.replace), w = P.call(U, String.prototype.slice), k = P.call(U, RegExp.prototype.exec), V = /[^%.[\]]+|\[(?:(-?\d+(?:\.\d+)?)|(["'])((?:(?!\2)[^\\]|\\.)*?)\2)\]|(?=(?:\.|\[\])(?:\.|\[\]|%$))/g, Y = /\\(\\)?/g, W = function(j) {
    var Q = w(j, 0, 1), tt = w(j, -1);
    if (Q === "%" && tt !== "%")
      throw new a("invalid intrinsic syntax, expected closing `%`");
    if (tt === "%" && Q !== "%")
      throw new a("invalid intrinsic syntax, expected opening `%`");
    var q = [];
    return A(j, V, function(Z, et, rt, st) {
      q[q.length] = rt ? A(st, Y, "$1") : et || Z;
    }), q;
  }, $ = function(j, Q) {
    var tt = j, q;
    if (O(M, tt) && (q = M[tt], tt = "%" + q[0] + "%"), O(z, tt)) {
      var Z = z[tt];
      if (Z === N && (Z = T(tt)), typeof Z > "u" && !Q)
        throw new o("intrinsic " + j + " exists, but is not available. Please file an issue!");
      return {
        alias: q,
        name: tt,
        value: Z
      };
    }
    throw new a("intrinsic " + j + " does not exist!");
  };
  return Fs = function(j, Q) {
    if (typeof j != "string" || j.length === 0)
      throw new o("intrinsic name must be a non-empty string");
    if (arguments.length > 1 && typeof Q != "boolean")
      throw new o('"allowMissing" argument must be a boolean');
    if (k(/^%?[^%]*%?$/, j) === null)
      throw new a("`%` may not be present anywhere but at the beginning and end of the intrinsic name");
    var tt = W(j), q = tt.length > 0 ? tt[0] : "", Z = $("%" + q + "%", Q), et = Z.name, rt = Z.value, st = !1, wt = Z.alias;
    wt && (q = wt[0], _(tt, E([0, 1], wt)));
    for (var qt = 1, Kt = !0; qt < tt.length; qt += 1) {
      var $t = tt[qt], ye = w($t, 0, 1), De = w($t, -1);
      if ((ye === '"' || ye === "'" || ye === "`" || De === '"' || De === "'" || De === "`") && ye !== De)
        throw new a("property names with quotes must have matching quotes");
      if (($t === "constructor" || !Kt) && (st = !0), q += "." + $t, et = "%" + q + "%", O(z, et))
        rt = z[et];
      else if (rt != null) {
        if (!($t in rt)) {
          if (!Q)
            throw new o("base intrinsic for " + j + " exists, but the property is not available.");
          return;
        }
        if (S && qt + 1 >= tt.length) {
          var jt = S(rt, $t);
          Kt = !!jt, Kt && "get" in jt && !("originalValue" in jt.get) ? rt = jt.get : rt = rt[$t];
        } else
          Kt = O(rt, $t), rt = rt[$t];
        Kt && !st && (z[et] = rt);
      }
    }
    return rt;
  }, Fs;
}
var Ls, Vh;
function Tu() {
  if (Vh) return Ls;
  Vh = 1;
  var i = /* @__PURE__ */ oo(), t = bu(), e = t([i("%String.prototype.indexOf%")]);
  return Ls = function(n, s) {
    var a = (
      /** @type {(this: unknown, ...args: unknown[]) => unknown} */
      i(n, !!s)
    );
    return typeof a == "function" && e(n, ".prototype.") > -1 ? t(
      /** @type {const} */
      [a]
    ) : a;
  }, Ls;
}
var Bs, Hh;
function Eu() {
  if (Hh) return Bs;
  Hh = 1;
  var i = /* @__PURE__ */ oo(), t = /* @__PURE__ */ Tu(), e = /* @__PURE__ */ In(), r = /* @__PURE__ */ qr(), n = i("%Map%", !0), s = t("Map.prototype.get", !0), a = t("Map.prototype.set", !0), o = t("Map.prototype.has", !0), h = t("Map.prototype.delete", !0), l = t("Map.prototype.size", !0);
  return Bs = !!n && /** @type {Exclude<import('.'), false>} */
  function() {
    var c, f = {
      assert: function(p) {
        if (!f.has(p))
          throw new r("Side channel does not contain " + e(p));
      },
      delete: function(p) {
        if (c) {
          var v = h(c, p);
          return l(c) === 0 && (c = void 0), v;
        }
        return !1;
      },
      get: function(p) {
        if (c)
          return s(c, p);
      },
      has: function(p) {
        return c ? o(c, p) : !1;
      },
      set: function(p, v) {
        c || (c = new n()), a(c, p, v);
      }
    };
    return f;
  }, Bs;
}
var Ns, jh;
function nd() {
  if (jh) return Ns;
  jh = 1;
  var i = /* @__PURE__ */ oo(), t = /* @__PURE__ */ Tu(), e = /* @__PURE__ */ In(), r = Eu(), n = /* @__PURE__ */ qr(), s = i("%WeakMap%", !0), a = t("WeakMap.prototype.get", !0), o = t("WeakMap.prototype.set", !0), h = t("WeakMap.prototype.has", !0), l = t("WeakMap.prototype.delete", !0);
  return Ns = s ? (
    /** @type {Exclude<import('.'), false>} */
    function() {
      var c, f, p = {
        assert: function(v) {
          if (!p.has(v))
            throw new n("Side channel does not contain " + e(v));
        },
        delete: function(v) {
          if (s && v && (typeof v == "object" || typeof v == "function")) {
            if (c)
              return l(c, v);
          } else if (r && f)
            return f.delete(v);
          return !1;
        },
        get: function(v) {
          return s && v && (typeof v == "object" || typeof v == "function") && c ? a(c, v) : f && f.get(v);
        },
        has: function(v) {
          return s && v && (typeof v == "object" || typeof v == "function") && c ? h(c, v) : !!f && f.has(v);
        },
        set: function(v, m) {
          s && v && (typeof v == "object" || typeof v == "function") ? (c || (c = new s()), o(c, v, m)) : r && (f || (f = r()), f.set(v, m));
        }
      };
      return p;
    }
  ) : r, Ns;
}
var Us, zh;
function ho() {
  if (zh) return Us;
  zh = 1;
  var i = /* @__PURE__ */ qr(), t = /* @__PURE__ */ In(), e = Ff(), r = Eu(), n = nd(), s = n || r || e;
  return Us = function() {
    var o, h = {
      assert: function(l) {
        if (!h.has(l)) {
          var u = l && Object(l) === l ? "the given object key" : t(l);
          throw new i("Side channel does not contain " + u);
        }
      },
      delete: function(l) {
        return !!o && o.delete(l);
      },
      get: function(l) {
        return o && o.get(l);
      },
      has: function(l) {
        return !!o && o.has(l);
      },
      set: function(l, u) {
        o || (o = s()), o.set(l, u);
      }
    };
    return h;
  }, Us;
}
var ks, Yh;
function lo() {
  if (Yh) return ks;
  Yh = 1;
  var i = String.prototype.replace, t = /%20/g, e = {
    RFC1738: "RFC1738",
    RFC3986: "RFC3986",
    WHATWG: "WHATWG"
  };
  return ks = {
    default: e.RFC3986,
    formatters: {
      RFC1738: function(r) {
        return i.call(r, t, "+");
      },
      RFC3986: function(r) {
        return String(r);
      },
      WHATWG: function(r) {
        return i.call(r, t, "+");
      }
    },
    RFC1738: e.RFC1738,
    RFC3986: e.RFC3986,
    WHATWG: e.WHATWG
  }, ks;
}
var Gs, Wh;
function Su() {
  if (Wh) return Gs;
  Wh = 1;
  var i = /* @__PURE__ */ lo(), t = ho(), e = /* @__PURE__ */ gu(), r = Object.prototype.hasOwnProperty, n = Array.isArray, s = t(), a = function(_, A) {
    return s.set(_, A), _;
  }, o = function(_) {
    return s.has(_);
  }, h = function(_) {
    return s.get(_);
  }, l = function(_, A) {
    s.set(_, A);
  }, u = t(), c = function(_, A) {
    return u.set(_, A), _;
  }, f = function(_) {
    return u.has(_);
  }, p = function(_) {
    return u.get(_);
  }, v = (function() {
    for (var E = [], _ = 0; _ < 256; ++_)
      E[E.length] = "%" + ((_ < 16 ? "0" : "") + _.toString(16)).toUpperCase();
    return E;
  })(), m = function(_) {
    for (; _.length > 1; ) {
      var A = _.pop(), w = A.obj[A.prop];
      if (n(w)) {
        for (var k = [], V = 0; V < w.length; ++V)
          typeof w[V] < "u" && (k[k.length] = w[V]);
        A.obj[A.prop] = k;
      }
    }
  }, d = function(_, A) {
    for (var w = A && A.plainObjects ? { __proto__: null } : {}, k = 0; k < _.length; ++k)
      typeof _[k] < "u" && (w[k] = _[k]);
    return w;
  }, x = function(_, A, w) {
    A === "__proto__" && e ? e(_, A, {
      configurable: !0,
      enumerable: !0,
      value: w,
      writable: !0
    }) : _[A] = w;
  }, S = function(_, A) {
    for (var w = A, k = Object.keys(_), V = 0; V < k.length; ++V) {
      var Y = parseInt(k[V], 10);
      String(Y) === k[V] && Y > w && (w = Y);
    }
    return w;
  }, C = function(_) {
    for (var A = 0, w = 0; w < _.length; ++w)
      r.call(_, w) && (A += 1);
    return A;
  }, D = function(_, A, w) {
    var k = [_, A];
    if (w && typeof w.arrayLimit == "number" && k.length > w.arrayLimit) {
      if (w.throwOnLimitExceeded)
        throw new RangeError("Array limit exceeded. Only " + w.arrayLimit + " element" + (w.arrayLimit === 1 ? "" : "s") + " allowed in an array.");
      return a(d(k, w), 1);
    }
    return k;
  }, y = function E(_, A, w) {
    if (!A)
      return _;
    if (typeof A != "object" && typeof A != "function") {
      if (n(_)) {
        var k = _.length;
        if (w && typeof w.arrayLimit == "number" && C(_) >= w.arrayLimit) {
          if (w.throwOnLimitExceeded)
            throw new RangeError("Array limit exceeded. Only " + w.arrayLimit + " element" + (w.arrayLimit === 1 ? "" : "s") + " allowed in an array.");
          return a(d(_.concat(A), w), k);
        }
        _[k] = A;
      } else if (_ && typeof _ == "object")
        if (o(_)) {
          var V = h(_) + 1;
          _[V] = A, l(_, V);
        } else if (w && w.strictMerge && f(_)) {
          var Y = p(_) + 1;
          if (w.throwOnLimitExceeded && typeof w.arrayLimit == "number" && Y >= w.arrayLimit)
            throw new RangeError("Array limit exceeded. Only " + w.arrayLimit + " element" + (w.arrayLimit === 1 ? "" : "s") + " allowed in an array.");
          _[Y] = A, c(_, Y);
        } else if (w && w.strictMerge) {
          var W = D(_, A, w);
          return n(W) ? c(W, 1) : W;
        } else (w && (w.plainObjects || w.allowPrototypes) || !r.call(Object.prototype, A)) && (_[A] = !0);
      else
        return D(_, A, w);
      return _;
    }
    if (!_ || typeof _ != "object") {
      if (o(A)) {
        for (var $ = Object.keys(A), J = w && w.plainObjects ? { __proto__: null, 0: _ } : { 0: _ }, j = 0; j < $.length; j++) {
          var Q = parseInt($[j], 10);
          J[Q + 1] = A[$[j]];
        }
        return a(J, h(A) + 1);
      }
      var tt = [_].concat(A);
      if (w && typeof w.arrayLimit == "number" && tt.length > w.arrayLimit) {
        if (w.throwOnLimitExceeded)
          throw new RangeError("Array limit exceeded. Only " + w.arrayLimit + " element" + (w.arrayLimit === 1 ? "" : "s") + " allowed in an array.");
        return a(d(tt, w), tt.length - 1);
      }
      return tt;
    }
    var q = _;
    if (n(_) && !n(A) && (q = d(_, w), f(_) && c(q, _.length - 1)), n(_) && n(A)) {
      if (A.forEach(function(Z, et) {
        if (r.call(_, et)) {
          var rt = _[et];
          rt && typeof rt == "object" && Z && typeof Z == "object" ? _[et] = E(rt, Z, w) : _[_.length] = Z;
        } else
          _[et] = Z;
      }), w && typeof w.arrayLimit == "number" && C(_) > w.arrayLimit) {
        if (w.throwOnLimitExceeded)
          throw new RangeError("Array limit exceeded. Only " + w.arrayLimit + " element" + (w.arrayLimit === 1 ? "" : "s") + " allowed in an array.");
        return a(d(_, w), _.length - 1);
      }
      return _;
    }
    return Object.keys(A).reduce(function(Z, et) {
      var rt = A[et];
      if (r.call(Z, et) ? x(Z, et, E(Z[et], rt, w)) : x(Z, et, rt), o(A) && !o(Z) && a(Z, S(Z, h(A))), o(Z)) {
        var st = parseInt(et, 10);
        String(st) === et && st >= 0 && st > h(Z) && l(Z, st);
      }
      if (f(Z)) {
        var wt = parseInt(et, 10);
        String(wt) === et && wt > p(Z) && c(Z, wt);
      }
      return Z;
    }, q);
  }, b = function(_, A) {
    return Object.keys(A).reduce(function(w, k) {
      return x(w, k, A[k]), w;
    }, _);
  }, g = function(E, _, A) {
    if (typeof E == "string" && E.indexOf("%") === -1)
      return E.indexOf("+") === -1 ? E : E.replace(/\+/g, " ");
    var w = E.replace(/\+/g, " ");
    if (A === "iso-8859-1")
      return w.replace(/%[0-9a-f]{2}/gi, unescape);
    try {
      return decodeURIComponent(w);
    } catch {
      return w;
    }
  }, B = typeof Symbol == "function" && typeof Symbol.toPrimitive == "symbol", R = Array.prototype.join, L = Array.prototype.toString, U = Object.prototype.toString, N = function E(_, A) {
    if (!_ || typeof _ != "object" && typeof _ != "function" || B && _[Symbol.toPrimitive] != null)
      return _;
    if (n(_) && _.toString === L && _.join === R) {
      var w = A || t();
      if (w.has(_))
        return "";
      w.set(_, !0);
      for (var k, V = 0; V < _.length; V += 1) {
        var Y = _[V], W = E(Y, w);
        if (!k && W !== Y) {
          k = [];
          for (var $ = 0; $ < V; $ += 1)
            k[$] = _[$];
        }
        k && (k[V] = W);
      }
      return w.delete(_), k || _;
    }
    if (typeof _.toString == "function")
      return _;
    var J = _.valueOf;
    if (typeof J == "function") {
      var j = J.call(_);
      if (!j || typeof j != "object" && typeof j != "function")
        return String(j);
    }
    return U.call(_);
  }, G = 1024, z = function(_, A, w, k, V) {
    if (_.length === 0)
      return _;
    var Y = _;
    if (typeof _ == "symbol" ? Y = Symbol.prototype.toString.call(_) : typeof _ != "string" && (Y = String(N(_))), w === "iso-8859-1")
      return escape(Y).replace(/%u[0-9a-f]{4}/gi, function(et) {
        return "%26%23" + parseInt(et.slice(2), 16) + "%3B";
      }).replace(/\+/g, "%2B");
    for (var W = "", $ = 0; $ < Y.length; $ += G) {
      var J = Y.length >= G ? Y.slice($, $ + G) : Y;
      if ($ + G < Y.length) {
        var j = J.charCodeAt(J.length - 1);
        j >= 55296 && j <= 56319 && (J = J.slice(0, -1), $ -= 1);
      }
      for (var Q = [], tt = 0; tt < J.length; ++tt) {
        var q = J.charCodeAt(tt);
        if (q === 45 || q === 46 || q === 95 || q === 126 && V !== i.WHATWG || q >= 48 && q <= 57 || q >= 65 && q <= 90 || q >= 97 && q <= 122 || V === i.RFC1738 && (q === 40 || q === 41) || V === i.WHATWG && q === 42) {
          Q[Q.length] = J.charAt(tt);
          continue;
        }
        if (q < 128) {
          Q[Q.length] = v[q];
          continue;
        }
        if (q < 2048) {
          Q[Q.length] = v[192 | q >> 6] + v[128 | q & 63];
          continue;
        }
        if (q < 55296 || q >= 57344) {
          Q[Q.length] = v[224 | q >> 12] + v[128 | q >> 6 & 63] + v[128 | q & 63];
          continue;
        }
        var Z = J.charCodeAt(tt + 1);
        q <= 56319 && Z >= 56320 && Z <= 57343 ? (tt += 1, q = 65536 + ((q & 1023) << 10 | Z & 1023), Q[Q.length] = v[240 | q >> 18] + v[128 | q >> 12 & 63] + v[128 | q >> 6 & 63] + v[128 | q & 63]) : Q[Q.length] = "%EF%BF%BD";
      }
      W += Q.join("");
    }
    return W;
  }, X = function(_) {
    for (var A = [{ obj: { o: _ }, prop: "o" }], w = t(), k = 0; k < A.length; ++k)
      for (var V = A[k], Y = V.obj[V.prop], W = Object.keys(Y), $ = 0; $ < W.length; ++$) {
        var J = W[$], j = Y[J];
        typeof j == "object" && j !== null && !w.has(j) && (A[A.length] = { obj: Y, prop: J }, w.set(j, !0));
      }
    return m(A), _;
  }, T = function(_) {
    return Object.prototype.toString.call(_) === "[object RegExp]";
  }, M = function(_) {
    return !_ || typeof _ != "object" ? !1 : !!(_.constructor && typeof _.constructor.isBuffer == "function" && _.constructor.isBuffer(_));
  }, P = function(_, A, w, k, V) {
    if (o(_)) {
      if (V)
        throw new RangeError("Array limit exceeded. Only " + w + " element" + (w === 1 ? "" : "s") + " allowed in an array.");
      for (var Y = n(A) ? A : [A], W = h(_), $ = 0; $ < Y.length; ++$)
        W += 1, _[W] = Y[$];
      return l(_, W), _;
    }
    var J = [].concat(_, A);
    if (J.length > w) {
      if (V)
        throw new RangeError("Array limit exceeded. Only " + w + " element" + (w === 1 ? "" : "s") + " allowed in an array.");
      return a(d(J, { plainObjects: k }), J.length - 1);
    }
    return J;
  }, O = function(_, A) {
    if (n(_)) {
      for (var w = [], k = 0; k < _.length; k += 1)
        w[w.length] = A(_[k]);
      return w;
    }
    return A(_);
  };
  return Gs = {
    arrayToObject: d,
    assign: b,
    combine: P,
    compact: X,
    decode: g,
    encode: z,
    isBuffer: M,
    isOverflow: o,
    isRegExp: T,
    markOverflow: a,
    maybeMap: O,
    merge: y,
    setProperty: x,
    toCoercible: N
  }, Gs;
}
var Xs, qh;
function sd() {
  if (qh) return Xs;
  qh = 1;
  var i = ho(), t = /* @__PURE__ */ Su(), e = /* @__PURE__ */ lo(), r = Object.prototype.hasOwnProperty, n = {
    brackets: function(d) {
      return d + "[]";
    },
    comma: "comma",
    indices: function(d, x) {
      return d + "[" + x + "]";
    },
    repeat: function(d) {
      return d;
    }
  }, s = Array.isArray, a = Array.prototype.push, o = function(m, d) {
    a.apply(m, s(d) ? d : [d]);
  }, h = Date.prototype.toISOString, l = e.default, u = {
    addQueryPrefix: !1,
    allowDots: !1,
    allowEmptyArrays: !1,
    arrayFormat: "indices",
    charset: "utf-8",
    charsetSentinel: !1,
    commaRoundTrip: !1,
    delimiter: "&",
    depth: 1 / 0,
    encode: !0,
    encodeDotInKeys: !1,
    encoder: t.encode,
    encodeValuesOnly: !1,
    filter: void 0,
    format: l,
    formatter: e.formatters[l],
    // deprecated
    indices: !1,
    serializeDate: function(d) {
      return h.call(d);
    },
    skipNulls: !1,
    strictNullHandling: !1
  }, c = function(d) {
    return typeof d == "string" || typeof d == "number" || typeof d == "boolean" || typeof d == "symbol" || typeof d == "bigint";
  }, f = {}, p = function m(d, x, S, C, D, y, b, g, B, R, L, U, N, G, z, X, T, M, P, O) {
    var E = d;
    if (O > P)
      throw new RangeError("Input depth exceeded depth option of " + P);
    for (var _ = M, A = 0, w = !1; (_ = _.get(f)) !== void 0 && !w; ) {
      var k = _.get(d);
      if (A += 1, typeof k < "u") {
        if (k === A)
          throw new RangeError("Cyclic object value");
        w = !0;
      }
      typeof _.get(f) > "u" && (A = 0);
    }
    if (E = typeof R == "function" ? R(x, E) : E, E instanceof Date ? E = N(E) : S === "comma" && s(E) && (E = t.maybeMap(E, function(st) {
      return st instanceof Date ? N(st) : st;
    })), E === null) {
      if (y)
        return z(B && !X ? B(x, u.encoder, T, "key", G) : x);
      E = "";
    }
    if (c(E) || t.isBuffer(E)) {
      if (B) {
        var V = X ? x : B(x, u.encoder, T, "key", G);
        return [z(V) + "=" + z(B(E, u.encoder, T, "value", G))];
      }
      return [z(x) + "=" + z(String(E))];
    }
    var Y = [];
    if (typeof E > "u")
      return Y;
    var W;
    if (S === "comma" && s(E))
      X && B && (E = t.maybeMap(E, function(st) {
        return st == null ? st : B(st, u.encoder, T, "value", G);
      })), W = [{ value: E.length > 0 ? t.toCoercible(E).join(",") || null : void 0 }];
    else if (s(R))
      W = R;
    else {
      var $ = Object.keys(E);
      W = L ? $.sort(L) : $;
    }
    var J = String(x), j = C && s(E) && E.length === 1 ? J + "[]" : J;
    if (D && s(E) && E.length === 0 && Object.keys(E).length === 0)
      return z(B && !X ? B(j, u.encoder, T, "key", G) : j) + "[]";
    for (var Q = 0; Q < W.length; ++Q) {
      var tt = W[Q], q = typeof tt == "object" && tt && typeof tt.value < "u" ? tt.value : E[tt];
      if (!(b && q === null)) {
        var Z = U && g ? String(tt).replace(/\./g, "%2E") : String(tt), et = s(E) ? typeof S == "function" ? S(j, Z) : j : j + (U ? "." + Z : "[" + Z + "]");
        M.set(d, A);
        var rt = i();
        rt.set(f, M), o(Y, m(
          q,
          et,
          S,
          C,
          D,
          y,
          b,
          g,
          S === "comma" && X && s(E) ? null : B,
          R,
          L,
          U,
          N,
          G,
          z,
          X,
          T,
          rt,
          P,
          O + 1
        ));
      }
    }
    return Y;
  }, v = function(d) {
    if (!d)
      return u;
    if (typeof d.allowEmptyArrays < "u" && typeof d.allowEmptyArrays != "boolean")
      throw new TypeError("`allowEmptyArrays` option can only be `true` or `false`, when provided");
    if (typeof d.encodeDotInKeys < "u" && typeof d.encodeDotInKeys != "boolean")
      throw new TypeError("`encodeDotInKeys` option can only be `true` or `false`, when provided");
    if (d.encoder !== null && typeof d.encoder < "u" && typeof d.encoder != "function")
      throw new TypeError("Encoder has to be a function.");
    var x = d.charset || u.charset;
    if (typeof d.charset < "u" && d.charset !== "utf-8" && d.charset !== "iso-8859-1")
      throw new TypeError("The charset option must be either utf-8, iso-8859-1, or undefined");
    var S = e.default;
    if (typeof d.format < "u") {
      if (!r.call(e.formatters, d.format))
        throw new TypeError("Unknown format option provided.");
      S = d.format;
    }
    var C = e.formatters[S], D = u.filter;
    (typeof d.filter == "function" || s(d.filter)) && (D = d.filter);
    var y;
    if (r.call(n, d.arrayFormat) ? y = d.arrayFormat : "indices" in d ? y = d.indices ? "indices" : "repeat" : y = u.arrayFormat, "commaRoundTrip" in d && typeof d.commaRoundTrip != "boolean")
      throw new TypeError("`commaRoundTrip` must be a boolean, or absent");
    var b = typeof d.allowDots > "u" ? d.encodeDotInKeys === !0 ? !0 : u.allowDots : !!d.allowDots;
    return {
      addQueryPrefix: typeof d.addQueryPrefix == "boolean" ? d.addQueryPrefix : u.addQueryPrefix,
      allowDots: b,
      allowEmptyArrays: typeof d.allowEmptyArrays == "boolean" ? !!d.allowEmptyArrays : u.allowEmptyArrays,
      arrayFormat: y,
      charset: x,
      charsetSentinel: typeof d.charsetSentinel == "boolean" ? d.charsetSentinel : u.charsetSentinel,
      commaRoundTrip: !!d.commaRoundTrip,
      delimiter: typeof d.delimiter > "u" ? u.delimiter : d.delimiter,
      depth: typeof d.depth == "number" ? d.depth : u.depth,
      encode: typeof d.encode == "boolean" ? d.encode : u.encode,
      encodeDotInKeys: typeof d.encodeDotInKeys == "boolean" ? d.encodeDotInKeys : u.encodeDotInKeys,
      encoder: typeof d.encoder == "function" ? d.encoder : u.encoder,
      encodeValuesOnly: typeof d.encodeValuesOnly == "boolean" ? d.encodeValuesOnly : u.encodeValuesOnly,
      filter: D,
      format: S,
      formatter: C,
      serializeDate: typeof d.serializeDate == "function" ? d.serializeDate : u.serializeDate,
      skipNulls: typeof d.skipNulls == "boolean" ? d.skipNulls : u.skipNulls,
      sort: typeof d.sort == "function" ? d.sort : null,
      strictNullHandling: typeof d.strictNullHandling == "boolean" ? d.strictNullHandling : u.strictNullHandling
    };
  };
  return Xs = function(m, d) {
    var x = m, S = v(d), C, D;
    typeof S.filter == "function" ? (D = S.filter, x = D("", x)) : s(S.filter) && (D = S.filter.slice(), C = D);
    var y = [];
    if (typeof x != "object" || x === null)
      return "";
    var b = n[S.arrayFormat], g = b === "comma" && S.commaRoundTrip;
    C || (C = Object.keys(x)), S.sort && C.sort(S.sort);
    for (var B = i(), R = 0; R < C.length; ++R) {
      var L = C[R];
      if (!(typeof L > "u" || L === null)) {
        var U = x[L];
        if (!(S.skipNulls && U === null)) {
          var N = S.encodeDotInKeys ? String(L).replace(/\./g, "%2E") : String(L);
          o(y, p(
            U,
            N,
            b,
            g,
            S.allowEmptyArrays,
            S.strictNullHandling,
            S.skipNulls,
            S.encodeDotInKeys,
            S.encode ? S.encoder : null,
            D,
            S.sort,
            S.allowDots,
            S.serializeDate,
            S.format,
            S.formatter,
            S.encodeValuesOnly,
            S.charset,
            B,
            S.depth,
            0
          ));
        }
      }
    }
    var G = y.join(S.delimiter), z = S.addQueryPrefix === !0 ? "?" : "";
    return S.charsetSentinel && (S.charset === "iso-8859-1" ? z += "utf8=%26%2310003%3B" + S.delimiter : z += "utf8=%E2%9C%93" + S.delimiter), G.length > 0 ? z + G : "";
  }, Xs;
}
var Vs, $h;
function ad() {
  if ($h) return Vs;
  $h = 1;
  var i = ho(), t = /* @__PURE__ */ Su(), e = Object.prototype.hasOwnProperty, r = Array.isArray, n = Object.getPrototypeOf, s = String.fromCharCode, a = function(b) {
    if (!b || typeof b != "object")
      return !1;
    if (r(b))
      return !0;
    var g = n(b);
    return g === Object.prototype || g === null;
  }, o = function(b) {
    if (r(b)) {
      var g = [];
      return g.length = b.length, g;
    }
    return n(b) === null ? { __proto__: null } : {};
  }, h = function(b) {
    for (var g = i(), B = {}, R = [{ source: b, target: B }], L = 0; L < R.length; ++L)
      for (var U = R[L].source, N = R[L].target, G = Object.keys(U), z = 0; z < G.length; ++z) {
        var X = U[G[z]];
        if (a(X)) {
          if (!g.has(X)) {
            var T = o(X);
            g.set(X, T), R[R.length] = { source: X, target: T };
          }
          t.setProperty(N, G[z], g.get(X));
        } else
          t.setProperty(N, G[z], X);
      }
    return B;
  }, l = {
    allowDots: !1,
    allowEmptyArrays: !1,
    allowPrototypes: !1,
    allowSparse: !1,
    arrayLimit: 20,
    charset: "utf-8",
    charsetSentinel: !1,
    comma: !1,
    decodeDotInKeys: !1,
    decoder: t.decode,
    delimiter: "&",
    depth: 5,
    duplicates: "combine",
    ignoreQueryPrefix: !1,
    interpretNumericEntities: !1,
    parameterLimit: 1e3,
    parseArrays: !0,
    plainObjects: !1,
    strictDepth: !1,
    strictMerge: !0,
    strictNullHandling: !1,
    throwOnLimitExceeded: !1
  }, u = function(y) {
    return y.replace(/&#(\d+);/g, function(b, g) {
      var B = parseInt(g, 10);
      return B > 65535 && B <= 1114111 ? (B -= 65536, s(55296 | B >> 10, 56320 | B & 1023)) : s(B);
    });
  }, c = function(y, b, g) {
    if (y && typeof y == "string" && b.comma && y.indexOf(",") > -1) {
      if (b.throwOnLimitExceeded)
        for (var B = 0, R = y.indexOf(","); R > -1; ) {
          if (B += 1, B >= b.arrayLimit)
            throw new RangeError("Array limit exceeded. Only " + b.arrayLimit + " element" + (b.arrayLimit === 1 ? "" : "s") + " allowed in an array.");
          R = y.indexOf(",", R + 1);
        }
      return y.split(",");
    }
    if (b.throwOnLimitExceeded && g >= b.arrayLimit && g > 0)
      throw new RangeError("Array limit exceeded. Only " + b.arrayLimit + " element" + (b.arrayLimit === 1 ? "" : "s") + " allowed in an array.");
    return y;
  }, f = "utf8=%26%2310003%3B", p = "utf8=%E2%9C%93", v = function(b, g) {
    var B = { __proto__: null }, R = g.ignoreQueryPrefix ? b.replace(/^\?/, "") : b;
    R = R.replace(/%5B/gi, "[").replace(/%5D/gi, "]");
    var L = g.parameterLimit === 1 / 0 ? void 0 : g.parameterLimit, U = R.split(
      g.delimiter,
      g.throwOnLimitExceeded && typeof L < "u" ? L + 1 : L
    );
    if (g.throwOnLimitExceeded && typeof L < "u" && U.length > L)
      throw new RangeError("Parameter limit exceeded. Only " + L + " parameter" + (L === 1 ? "" : "s") + " allowed.");
    var N = -1, G, z = g.charset;
    if (g.charsetSentinel)
      for (G = 0; G < U.length; ++G)
        U[G].indexOf("utf8=") === 0 && (U[G] === p ? z = "utf-8" : U[G] === f && (z = "iso-8859-1"), N = G, G = U.length);
    for (G = 0; G < U.length; ++G)
      if (G !== N) {
        var X = U[G], T = X.indexOf("]="), M = T === -1 ? X.indexOf("=") : T + 1, P = M > 1 && X.slice(M - 2, M) === "[]", O, E;
        if (M === -1 ? (O = g.decoder(X, l.decoder, z, "key"), E = g.strictNullHandling ? null : "") : (O = g.decoder(X.slice(0, M), l.decoder, z, "key"), O !== null && (E = t.maybeMap(
          c(
            X.slice(M + 1),
            g,
            r(B[O]) && (g.duplicates === "combine" || P) ? B[O].length : 0
          ),
          function(A) {
            return g.decoder(A, l.decoder, z, "value");
          }
        ))), E && g.interpretNumericEntities && z === "iso-8859-1" && (E = t.maybeMap(E, function(A) {
          return A && u(String(A));
        })), P && (E = r(E) ? [E] : E), g.comma && r(E) && E.length > g.arrayLimit && (E = t.combine([], E, g.arrayLimit, g.plainObjects, g.throwOnLimitExceeded)), O !== null) {
          var _ = e.call(B, O);
          _ && (g.duplicates === "combine" || P) ? B[O] = t.combine(
            B[O],
            E,
            g.arrayLimit,
            g.plainObjects,
            g.throwOnLimitExceeded
          ) : (!_ || g.duplicates === "last") && (B[O] = E);
        }
      }
    return B;
  }, m = function(b) {
    return b.charAt(0) === "[" && b.charAt(b.length - 1) === "]" ? b.slice(1, -1) : b;
  }, d = function(y, b, g, B) {
    var R = 0;
    if (y.length > 0 && y[y.length - 1] === "[]") {
      var L = y.slice(0, -1).join("");
      R = Array.isArray(b) && b[L] ? b[L].length : 0;
    }
    for (var U = B ? b : c(b, g, R), N = y.length - 1; N >= 0; --N) {
      var G, z = y[N];
      if (z === "[]" && g.parseArrays)
        t.isOverflow(U) ? G = U : G = g.allowEmptyArrays && (U === "" || g.strictNullHandling && U === null) ? [] : t.combine(
          [],
          U,
          g.arrayLimit,
          g.plainObjects,
          g.throwOnLimitExceeded
        );
      else {
        G = g.plainObjects ? { __proto__: null } : {};
        var X = m(z), T = g.decodeDotInKeys ? X.replace(/%2E/gi, ".") : X, M = parseInt(T, 10), P = !isNaN(M) && z !== T && String(M) === T && M >= 0 && g.parseArrays;
        if (!g.parseArrays && T === "")
          G[0] = U;
        else if (P && M < g.arrayLimit)
          G = [], G[M] = U;
        else {
          if (P && g.throwOnLimitExceeded)
            throw new RangeError("Array limit exceeded. Only " + g.arrayLimit + " element" + (g.arrayLimit === 1 ? "" : "s") + " allowed in an array.");
          P ? (G[M] = U, t.markOverflow(G, M)) : T !== "__proto__" && (G[T] = U);
        }
      }
      U = G;
    }
    return U;
  }, x = function(b) {
    for (var g = "", B = 0, R = 0; R < b.length; R += 1) {
      var L = b.charCodeAt(R);
      if (L === 91)
        B += 1, g += "[";
      else if (L === 93)
        B > 0 && (B -= 1), g += "]";
      else if (L === 46 && B === 0 && R + 1 < b.length && b.charCodeAt(R + 1) !== 46 && b.charCodeAt(R + 1) !== 91) {
        for (var U = R + 1, N = U; N < b.length && b.charCodeAt(N) !== 46 && b.charCodeAt(N) !== 91; )
          N += 1;
        g += "[" + b.slice(U, N) + "]", R = N - 1;
      } else
        g += b.charAt(R);
    }
    return g;
  }, S = function(b, g) {
    var B = g.allowDots ? x(b) : b;
    if (g.depth <= 0)
      return !g.plainObjects && e.call(Object.prototype, m(B)) && !g.allowPrototypes ? void 0 : [B];
    var R = [], L = B.indexOf("["), U = L >= 0 ? B.slice(0, L) : B;
    if (U) {
      if (!g.plainObjects && e.call(Object.prototype, U) && !g.allowPrototypes)
        return;
      R[R.length] = U;
    }
    for (var N = B.length, G = L, z = 0; G >= 0 && z < g.depth; ) {
      for (var X = 1, T = G + 1, M = -1; T < N && M < 0; ) {
        var P = B.charCodeAt(T);
        P === 91 ? X += 1 : P === 93 && (X -= 1, X === 0 && (M = T)), T += 1;
      }
      if (M < 0)
        return R[R.length] = "[" + B.slice(G) + "]", R;
      var O = B.slice(G, M + 1), E = O.slice(1, -1);
      if (!g.plainObjects && e.call(Object.prototype, E) && !g.allowPrototypes)
        return;
      R[R.length] = O, z += 1, G = B.indexOf("[", M + 1);
    }
    if (G >= 0) {
      if (g.strictDepth === !0)
        throw new RangeError("Input depth exceeded depth option of " + g.depth + " and strictDepth is true");
      R[R.length] = "[" + B.slice(G) + "]";
    }
    return R;
  }, C = function(b, g, B, R) {
    if (b) {
      var L = S(b, B);
      if (L)
        return d(L, g, B, R);
    }
  }, D = function(b) {
    if (!b)
      return l;
    if (typeof b.allowEmptyArrays < "u" && typeof b.allowEmptyArrays != "boolean")
      throw new TypeError("`allowEmptyArrays` option can only be `true` or `false`, when provided");
    if (typeof b.decodeDotInKeys < "u" && typeof b.decodeDotInKeys != "boolean")
      throw new TypeError("`decodeDotInKeys` option can only be `true` or `false`, when provided");
    if (b.decoder !== null && typeof b.decoder < "u" && typeof b.decoder != "function")
      throw new TypeError("Decoder has to be a function.");
    if (typeof b.charset < "u" && b.charset !== "utf-8" && b.charset !== "iso-8859-1")
      throw new TypeError("The charset option must be either utf-8, iso-8859-1, or undefined");
    if (typeof b.throwOnLimitExceeded < "u" && typeof b.throwOnLimitExceeded != "boolean")
      throw new TypeError("`throwOnLimitExceeded` option must be a boolean");
    var g = typeof b.charset > "u" ? l.charset : b.charset, B = typeof b.duplicates > "u" ? l.duplicates : b.duplicates;
    if (B !== "combine" && B !== "first" && B !== "last")
      throw new TypeError("The duplicates option must be either combine, first, or last");
    var R = typeof b.allowDots > "u" ? b.decodeDotInKeys === !0 ? !0 : l.allowDots : !!b.allowDots;
    return {
      allowDots: R,
      allowEmptyArrays: typeof b.allowEmptyArrays == "boolean" ? !!b.allowEmptyArrays : l.allowEmptyArrays,
      allowPrototypes: typeof b.allowPrototypes == "boolean" ? b.allowPrototypes : l.allowPrototypes,
      allowSparse: typeof b.allowSparse == "boolean" ? b.allowSparse : l.allowSparse,
      arrayLimit: typeof b.arrayLimit == "number" ? b.arrayLimit : l.arrayLimit,
      charset: g,
      charsetSentinel: typeof b.charsetSentinel == "boolean" ? b.charsetSentinel : l.charsetSentinel,
      comma: typeof b.comma == "boolean" ? b.comma : l.comma,
      decodeDotInKeys: typeof b.decodeDotInKeys == "boolean" ? b.decodeDotInKeys : l.decodeDotInKeys,
      decoder: typeof b.decoder == "function" ? b.decoder : l.decoder,
      delimiter: typeof b.delimiter == "string" || t.isRegExp(b.delimiter) ? b.delimiter : l.delimiter,
      // eslint-disable-next-line no-implicit-coercion, no-extra-parens
      depth: typeof b.depth == "number" || b.depth === !1 ? +b.depth : l.depth,
      duplicates: B,
      ignoreQueryPrefix: b.ignoreQueryPrefix === !0,
      interpretNumericEntities: typeof b.interpretNumericEntities == "boolean" ? b.interpretNumericEntities : l.interpretNumericEntities,
      parameterLimit: typeof b.parameterLimit == "number" ? b.parameterLimit : l.parameterLimit,
      parseArrays: b.parseArrays !== !1,
      plainObjects: typeof b.plainObjects == "boolean" ? b.plainObjects : l.plainObjects,
      strictDepth: typeof b.strictDepth == "boolean" ? !!b.strictDepth : l.strictDepth,
      strictMerge: typeof b.strictMerge == "boolean" ? !!b.strictMerge : l.strictMerge,
      strictNullHandling: typeof b.strictNullHandling == "boolean" ? b.strictNullHandling : l.strictNullHandling,
      throwOnLimitExceeded: typeof b.throwOnLimitExceeded == "boolean" ? b.throwOnLimitExceeded : !1
    };
  };
  return Vs = function(y, b) {
    var g = D(b);
    if (y === "" || y === null || typeof y > "u")
      return g.plainObjects ? { __proto__: null } : {};
    for (var B = typeof y == "string" ? v(y, g) : h(y), R = g.plainObjects ? { __proto__: null } : {}, L = Object.keys(B), U = 0; U < L.length; ++U) {
      var N = L[U], G = C(N, B[N], g, typeof y == "string");
      R = t.merge(R, G, g);
    }
    return g.allowSparse === !0 ? R : t.compact(R);
  }, Vs;
}
var Hs, Zh;
function od() {
  if (Zh) return Hs;
  Zh = 1;
  var i = /* @__PURE__ */ sd(), t = /* @__PURE__ */ ad(), e = /* @__PURE__ */ lo();
  return Hs = {
    formats: e,
    parse: t,
    stringify: i
  }, Hs;
}
var Kh;
function hd() {
  if (Kh) return sr;
  Kh = 1;
  var i = Cf();
  function t() {
    this.protocol = null, this.slashes = null, this.auth = null, this.host = null, this.port = null, this.hostname = null, this.hash = null, this.search = null, this.query = null, this.pathname = null, this.path = null, this.href = null;
  }
  var e = /^([a-z0-9.+-]+:)/i, r = /:[0-9]*$/, n = /^(\/\/?(?!\/)[^?\s]*)(\?[^\s]*)?$/, s = [
    "<",
    ">",
    '"',
    "`",
    " ",
    "\r",
    `
`,
    "	"
  ], a = [
    "{",
    "}",
    "|",
    "\\",
    "^",
    "`"
  ].concat(s), o = ["'"].concat(a), h = [
    "%",
    "/",
    "?",
    ";",
    "#"
  ].concat(o), l = [
    "/",
    "?",
    "#"
  ], u = 255, c = /^[+a-z0-9A-Z_-]{0,63}$/, f = /^([+a-z0-9A-Z_-]{0,63})(.*)$/, p = {
    javascript: !0,
    "javascript:": !0
  }, v = {
    javascript: !0,
    "javascript:": !0
  }, m = {
    http: !0,
    https: !0,
    ftp: !0,
    gopher: !0,
    file: !0,
    "http:": !0,
    "https:": !0,
    "ftp:": !0,
    "gopher:": !0,
    "file:": !0
  }, d = /* @__PURE__ */ od();
  function x(y, b, g) {
    if (y && typeof y == "object" && y instanceof t)
      return y;
    var B = new t();
    return B.parse(y, b, g), B;
  }
  t.prototype.parse = function(y, b, g) {
    if (typeof y != "string")
      throw new TypeError("Parameter 'url' must be a string, not " + typeof y);
    var B = y.indexOf("?"), R = B !== -1 && B < y.indexOf("#") ? "?" : "#", L = y.split(R), U = /\\/g;
    L[0] = L[0].replace(U, "/"), y = L.join(R);
    var N = y;
    if (N = N.trim(), !g && y.split("#").length === 1) {
      var G = n.exec(N);
      if (G)
        return this.path = N, this.href = N, this.pathname = G[1], G[2] ? (this.search = G[2], b ? this.query = d.parse(this.search.substr(1)) : this.query = this.search.substr(1)) : b && (this.search = "", this.query = {}), this;
    }
    var z = e.exec(N);
    if (z) {
      z = z[0];
      var X = z.toLowerCase();
      this.protocol = X, N = N.substr(z.length);
    }
    if (g || z || N.match(/^\/\/[^@/]+@[^@/]+/)) {
      var T = N.substr(0, 2) === "//";
      T && !(z && v[z]) && (N = N.substr(2), this.slashes = !0);
    }
    if (!v[z] && (T || z && !m[z])) {
      for (var M = -1, P = 0; P < l.length; P++) {
        var O = N.indexOf(l[P]);
        O !== -1 && (M === -1 || O < M) && (M = O);
      }
      var E, _;
      M === -1 ? _ = N.lastIndexOf("@") : _ = N.lastIndexOf("@", M), _ !== -1 && (E = N.slice(0, _), N = N.slice(_ + 1), this.auth = decodeURIComponent(E)), M = -1;
      for (var P = 0; P < h.length; P++) {
        var O = N.indexOf(h[P]);
        O !== -1 && (M === -1 || O < M) && (M = O);
      }
      M === -1 && (M = N.length), this.host = N.slice(0, M), N = N.slice(M), this.parseHost(), this.hostname = this.hostname || "";
      var A = this.hostname[0] === "[" && this.hostname[this.hostname.length - 1] === "]";
      if (!A)
        for (var w = this.hostname.split(/\./), P = 0, k = w.length; P < k; P++) {
          var V = w[P];
          if (V && !V.match(c)) {
            for (var Y = "", W = 0, $ = V.length; W < $; W++)
              V.charCodeAt(W) > 127 ? Y += "x" : Y += V[W];
            if (!Y.match(c)) {
              var J = w.slice(0, P), j = w.slice(P + 1), Q = V.match(f);
              Q && (J.push(Q[1]), j.unshift(Q[2])), j.length && (N = "/" + j.join(".") + N), this.hostname = J.join(".");
              break;
            }
          }
        }
      this.hostname.length > u ? this.hostname = "" : this.hostname = this.hostname.toLowerCase(), A || (this.hostname = i.toASCII(this.hostname));
      var tt = this.port ? ":" + this.port : "", q = this.hostname || "";
      this.host = q + tt, this.href += this.host, A && (this.hostname = this.hostname.substr(1, this.hostname.length - 2), N[0] !== "/" && (N = "/" + N));
    }
    if (!p[X])
      for (var P = 0, k = o.length; P < k; P++) {
        var Z = o[P];
        if (N.indexOf(Z) !== -1) {
          var et = encodeURIComponent(Z);
          et === Z && (et = escape(Z)), N = N.split(Z).join(et);
        }
      }
    var rt = N.indexOf("#");
    rt !== -1 && (this.hash = N.substr(rt), N = N.slice(0, rt));
    var st = N.indexOf("?");
    if (st !== -1 ? (this.search = N.substr(st), this.query = N.substr(st + 1), b && (this.query = d.parse(this.query)), N = N.slice(0, st)) : b && (this.search = "", this.query = {}), N && (this.pathname = N), m[X] && this.hostname && !this.pathname && (this.pathname = "/"), this.pathname || this.search) {
      var tt = this.pathname || "", wt = this.search || "";
      this.path = tt + wt;
    }
    return this.href = this.format(), this;
  };
  function S(y) {
    return typeof y == "string" && (y = x(y)), y instanceof t ? y.format() : t.prototype.format.call(y);
  }
  t.prototype.format = function() {
    var y = this.auth || "";
    y && (y = encodeURIComponent(y), y = y.replace(/%3A/i, ":"), y += "@");
    var b = this.protocol || "", g = this.pathname || "", B = this.hash || "", R = !1, L = "";
    this.host ? R = y + this.host : this.hostname && (R = y + (this.hostname.indexOf(":") === -1 ? this.hostname : "[" + this.hostname + "]"), this.port && (R += ":" + this.port)), this.query && typeof this.query == "object" && Object.keys(this.query).length && (L = d.stringify(this.query, {
      arrayFormat: "repeat",
      addQueryPrefix: !1
    }));
    var U = this.search || L && "?" + L || "";
    return b && b.substr(-1) !== ":" && (b += ":"), this.slashes || (!b || m[b]) && R !== !1 ? (R = "//" + (R || ""), g && g.charAt(0) !== "/" && (g = "/" + g)) : R || (R = ""), B && B.charAt(0) !== "#" && (B = "#" + B), U && U.charAt(0) !== "?" && (U = "?" + U), g = g.replace(/[?#]/g, function(N) {
      return encodeURIComponent(N);
    }), U = U.replace("#", "%23"), b + R + g + U + B;
  };
  function C(y, b) {
    return x(y, !1, !0).resolve(b);
  }
  t.prototype.resolve = function(y) {
    return this.resolveObject(x(y, !1, !0)).format();
  };
  function D(y, b) {
    return y ? x(y, !1, !0).resolveObject(b) : b;
  }
  return t.prototype.resolveObject = function(y) {
    if (typeof y == "string") {
      var b = new t();
      b.parse(y, !1, !0), y = b;
    }
    for (var g = new t(), B = Object.keys(this), R = 0; R < B.length; R++) {
      var L = B[R];
      g[L] = this[L];
    }
    if (g.hash = y.hash, y.href === "")
      return g.href = g.format(), g;
    if (y.slashes && !y.protocol) {
      for (var U = Object.keys(y), N = 0; N < U.length; N++) {
        var G = U[N];
        G !== "protocol" && (g[G] = y[G]);
      }
      return m[g.protocol] && g.hostname && !g.pathname && (g.pathname = "/", g.path = g.pathname), g.href = g.format(), g;
    }
    if (y.protocol && y.protocol !== g.protocol) {
      if (!m[y.protocol]) {
        for (var z = Object.keys(y), X = 0; X < z.length; X++) {
          var T = z[X];
          g[T] = y[T];
        }
        return g.href = g.format(), g;
      }
      if (g.protocol = y.protocol, !y.host && !v[y.protocol]) {
        for (var k = (y.pathname || "").split("/"); k.length && !(y.host = k.shift()); )
          ;
        y.host || (y.host = ""), y.hostname || (y.hostname = ""), k[0] !== "" && k.unshift(""), k.length < 2 && k.unshift(""), g.pathname = k.join("/");
      } else
        g.pathname = y.pathname;
      if (g.search = y.search, g.query = y.query, g.host = y.host || "", g.auth = y.auth, g.hostname = y.hostname || y.host, g.port = y.port, g.pathname || g.search) {
        var M = g.pathname || "", P = g.search || "";
        g.path = M + P;
      }
      return g.slashes = g.slashes || y.slashes, g.href = g.format(), g;
    }
    var O = g.pathname && g.pathname.charAt(0) === "/", E = y.host || y.pathname && y.pathname.charAt(0) === "/", _ = E || O || g.host && y.pathname, A = _, w = g.pathname && g.pathname.split("/") || [], k = y.pathname && y.pathname.split("/") || [], V = g.protocol && !m[g.protocol];
    if (V && (g.hostname = "", g.port = null, g.host && (w[0] === "" ? w[0] = g.host : w.unshift(g.host)), g.host = "", y.protocol && (y.hostname = null, y.port = null, y.host && (k[0] === "" ? k[0] = y.host : k.unshift(y.host)), y.host = null), _ = _ && (k[0] === "" || w[0] === "")), E)
      g.host = y.host || y.host === "" ? y.host : g.host, g.hostname = y.hostname || y.hostname === "" ? y.hostname : g.hostname, g.search = y.search, g.query = y.query, w = k;
    else if (k.length)
      w || (w = []), w.pop(), w = w.concat(k), g.search = y.search, g.query = y.query;
    else if (y.search != null) {
      if (V) {
        g.host = w.shift(), g.hostname = g.host;
        var Y = g.host && g.host.indexOf("@") > 0 ? g.host.split("@") : !1;
        Y && (g.auth = Y.shift(), g.hostname = Y.shift(), g.host = g.hostname);
      }
      return g.search = y.search, g.query = y.query, (g.pathname !== null || g.search !== null) && (g.path = (g.pathname ? g.pathname : "") + (g.search ? g.search : "")), g.href = g.format(), g;
    }
    if (!w.length)
      return g.pathname = null, g.search ? g.path = "/" + g.search : g.path = null, g.href = g.format(), g;
    for (var W = w.slice(-1)[0], $ = (g.host || y.host || w.length > 1) && (W === "." || W === "..") || W === "", J = 0, j = w.length; j >= 0; j--)
      W = w[j], W === "." ? w.splice(j, 1) : W === ".." ? (w.splice(j, 1), J++) : J && (w.splice(j, 1), J--);
    if (!_ && !A)
      for (; J--; J)
        w.unshift("..");
    _ && w[0] !== "" && (!w[0] || w[0].charAt(0) !== "/") && w.unshift(""), $ && w.join("/").substr(-1) !== "/" && w.push("");
    var Q = w[0] === "" || w[0] && w[0].charAt(0) === "/";
    if (V) {
      g.hostname = Q ? "" : w.length ? w.shift() : "", g.host = g.hostname;
      var Y = g.host && g.host.indexOf("@") > 0 ? g.host.split("@") : !1;
      Y && (g.auth = Y.shift(), g.hostname = Y.shift(), g.host = g.hostname);
    }
    return _ = _ || g.host && w.length, _ && !Q && w.unshift(""), w.length > 0 ? g.pathname = w.join("/") : (g.pathname = null, g.path = null), (g.pathname !== null || g.search !== null) && (g.path = (g.pathname ? g.pathname : "") + (g.search ? g.search : "")), g.auth = y.auth || g.auth, g.slashes = g.slashes || y.slashes, g.href = g.format(), g;
  }, t.prototype.parseHost = function() {
    var y = this.host, b = r.exec(y);
    b && (b = b[0], b !== ":" && (this.port = b.substr(1)), y = y.substr(0, y.length - b.length)), y && (this.hostname = y);
  }, sr.parse = x, sr.resolve = C, sr.resolveObject = D, sr.format = S, sr.Url = t, sr;
}
var js = hd();
/*!
 * @pixi/utils - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/utils is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
var He = {
  parse: js.parse,
  format: js.format,
  resolve: js.resolve
};
it.RETINA_PREFIX = /@([0-9\.]+)x/;
it.FAIL_IF_MAJOR_PERFORMANCE_CAVEAT = !1;
var Jh = !1, Qh = "6.5.10";
function ld(i) {
  var t;
  if (!Jh) {
    if (it.ADAPTER.getNavigator().userAgent.toLowerCase().indexOf("chrome") > -1) {
      var e = [
        `
 %c %c %c PixiJS ` + Qh + " - ✰ " + i + ` ✰  %c  %c  http://www.pixijs.com/  %c %c ♥%c♥%c♥ 

`,
        "background: #ff66a5; padding:5px 0;",
        "background: #ff66a5; padding:5px 0;",
        "color: #ff66a5; background: #030307; padding:5px 0;",
        "background: #ff66a5; padding:5px 0;",
        "background: #ffc3dc; padding:5px 0;",
        "background: #ff66a5; padding:5px 0;",
        "color: #ff2424; background: #fff; padding:5px 0;",
        "color: #ff2424; background: #fff; padding:5px 0;",
        "color: #ff2424; background: #fff; padding:5px 0;"
      ];
      (t = globalThis.console).log.apply(t, e);
    } else globalThis.console && globalThis.console.log("PixiJS " + Qh + " - " + i + " - http://www.pixijs.com/");
    Jh = !0;
  }
}
var zs;
function ud() {
  return typeof zs > "u" && (zs = (function() {
    var t = {
      stencil: !0,
      failIfMajorPerformanceCaveat: it.FAIL_IF_MAJOR_PERFORMANCE_CAVEAT
    };
    try {
      if (!it.ADAPTER.getWebGLRenderingContext())
        return !1;
      var e = it.ADAPTER.createCanvas(), r = e.getContext("webgl", t) || e.getContext("experimental-webgl", t), n = !!(r && r.getContextAttributes().stencil);
      if (r) {
        var s = r.getExtension("WEBGL_lose_context");
        s && s.loseContext();
      }
      return r = null, n;
    } catch {
      return !1;
    }
  })()), zs;
}
var cd = "#f0f8ff", fd = "#faebd7", dd = "#00ffff", pd = "#7fffd4", vd = "#f0ffff", md = "#f5f5dc", gd = "#ffe4c4", _d = "#000000", yd = "#ffebcd", xd = "#0000ff", bd = "#8a2be2", Td = "#a52a2a", Ed = "#deb887", Sd = "#5f9ea0", wd = "#7fff00", Pd = "#d2691e", Md = "#ff7f50", Cd = "#6495ed", Ad = "#fff8dc", Id = "#dc143c", Rd = "#00ffff", Od = "#00008b", Dd = "#008b8b", Fd = "#b8860b", Ld = "#a9a9a9", Bd = "#006400", Nd = "#a9a9a9", Ud = "#bdb76b", kd = "#8b008b", Gd = "#556b2f", Xd = "#ff8c00", Vd = "#9932cc", Hd = "#8b0000", jd = "#e9967a", zd = "#8fbc8f", Yd = "#483d8b", Wd = "#2f4f4f", qd = "#2f4f4f", $d = "#00ced1", Zd = "#9400d3", Kd = "#ff1493", Jd = "#00bfff", Qd = "#696969", tp = "#696969", ep = "#1e90ff", rp = "#b22222", ip = "#fffaf0", np = "#228b22", sp = "#ff00ff", ap = "#dcdcdc", op = "#f8f8ff", hp = "#daa520", lp = "#ffd700", up = "#808080", cp = "#008000", fp = "#adff2f", dp = "#808080", pp = "#f0fff0", vp = "#ff69b4", mp = "#cd5c5c", gp = "#4b0082", _p = "#fffff0", yp = "#f0e68c", xp = "#fff0f5", bp = "#e6e6fa", Tp = "#7cfc00", Ep = "#fffacd", Sp = "#add8e6", wp = "#f08080", Pp = "#e0ffff", Mp = "#fafad2", Cp = "#d3d3d3", Ap = "#90ee90", Ip = "#d3d3d3", Rp = "#ffb6c1", Op = "#ffa07a", Dp = "#20b2aa", Fp = "#87cefa", Lp = "#778899", Bp = "#778899", Np = "#b0c4de", Up = "#ffffe0", kp = "#00ff00", Gp = "#32cd32", Xp = "#faf0e6", Vp = "#ff00ff", Hp = "#800000", jp = "#66cdaa", zp = "#0000cd", Yp = "#ba55d3", Wp = "#9370db", qp = "#3cb371", $p = "#7b68ee", Zp = "#00fa9a", Kp = "#48d1cc", Jp = "#c71585", Qp = "#191970", tv = "#f5fffa", ev = "#ffe4e1", rv = "#ffe4b5", iv = "#ffdead", nv = "#000080", sv = "#fdf5e6", av = "#808000", ov = "#6b8e23", hv = "#ffa500", lv = "#ff4500", uv = "#da70d6", cv = "#eee8aa", fv = "#98fb98", dv = "#afeeee", pv = "#db7093", vv = "#ffefd5", mv = "#ffdab9", gv = "#cd853f", _v = "#ffc0cb", yv = "#dda0dd", xv = "#b0e0e6", bv = "#800080", Tv = "#663399", Ev = "#ff0000", Sv = "#bc8f8f", wv = "#4169e1", Pv = "#8b4513", Mv = "#fa8072", Cv = "#f4a460", Av = "#2e8b57", Iv = "#fff5ee", Rv = "#a0522d", Ov = "#c0c0c0", Dv = "#87ceeb", Fv = "#6a5acd", Lv = "#708090", Bv = "#708090", Nv = "#fffafa", Uv = "#00ff7f", kv = "#4682b4", Gv = "#d2b48c", Xv = "#008080", Vv = "#d8bfd8", Hv = "#ff6347", jv = "#40e0d0", zv = "#ee82ee", Yv = "#f5deb3", Wv = "#ffffff", qv = "#f5f5f5", $v = "#ffff00", Zv = "#9acd32", Kv = {
  aliceblue: cd,
  antiquewhite: fd,
  aqua: dd,
  aquamarine: pd,
  azure: vd,
  beige: md,
  bisque: gd,
  black: _d,
  blanchedalmond: yd,
  blue: xd,
  blueviolet: bd,
  brown: Td,
  burlywood: Ed,
  cadetblue: Sd,
  chartreuse: wd,
  chocolate: Pd,
  coral: Md,
  cornflowerblue: Cd,
  cornsilk: Ad,
  crimson: Id,
  cyan: Rd,
  darkblue: Od,
  darkcyan: Dd,
  darkgoldenrod: Fd,
  darkgray: Ld,
  darkgreen: Bd,
  darkgrey: Nd,
  darkkhaki: Ud,
  darkmagenta: kd,
  darkolivegreen: Gd,
  darkorange: Xd,
  darkorchid: Vd,
  darkred: Hd,
  darksalmon: jd,
  darkseagreen: zd,
  darkslateblue: Yd,
  darkslategray: Wd,
  darkslategrey: qd,
  darkturquoise: $d,
  darkviolet: Zd,
  deeppink: Kd,
  deepskyblue: Jd,
  dimgray: Qd,
  dimgrey: tp,
  dodgerblue: ep,
  firebrick: rp,
  floralwhite: ip,
  forestgreen: np,
  fuchsia: sp,
  gainsboro: ap,
  ghostwhite: op,
  goldenrod: hp,
  gold: lp,
  gray: up,
  green: cp,
  greenyellow: fp,
  grey: dp,
  honeydew: pp,
  hotpink: vp,
  indianred: mp,
  indigo: gp,
  ivory: _p,
  khaki: yp,
  lavenderblush: xp,
  lavender: bp,
  lawngreen: Tp,
  lemonchiffon: Ep,
  lightblue: Sp,
  lightcoral: wp,
  lightcyan: Pp,
  lightgoldenrodyellow: Mp,
  lightgray: Cp,
  lightgreen: Ap,
  lightgrey: Ip,
  lightpink: Rp,
  lightsalmon: Op,
  lightseagreen: Dp,
  lightskyblue: Fp,
  lightslategray: Lp,
  lightslategrey: Bp,
  lightsteelblue: Np,
  lightyellow: Up,
  lime: kp,
  limegreen: Gp,
  linen: Xp,
  magenta: Vp,
  maroon: Hp,
  mediumaquamarine: jp,
  mediumblue: zp,
  mediumorchid: Yp,
  mediumpurple: Wp,
  mediumseagreen: qp,
  mediumslateblue: $p,
  mediumspringgreen: Zp,
  mediumturquoise: Kp,
  mediumvioletred: Jp,
  midnightblue: Qp,
  mintcream: tv,
  mistyrose: ev,
  moccasin: rv,
  navajowhite: iv,
  navy: nv,
  oldlace: sv,
  olive: av,
  olivedrab: ov,
  orange: hv,
  orangered: lv,
  orchid: uv,
  palegoldenrod: cv,
  palegreen: fv,
  paleturquoise: dv,
  palevioletred: pv,
  papayawhip: vv,
  peachpuff: mv,
  peru: gv,
  pink: _v,
  plum: yv,
  powderblue: xv,
  purple: bv,
  rebeccapurple: Tv,
  red: Ev,
  rosybrown: Sv,
  royalblue: wv,
  saddlebrown: Pv,
  salmon: Mv,
  sandybrown: Cv,
  seagreen: Av,
  seashell: Iv,
  sienna: Rv,
  silver: Ov,
  skyblue: Dv,
  slateblue: Fv,
  slategray: Lv,
  slategrey: Bv,
  snow: Nv,
  springgreen: Uv,
  steelblue: kv,
  tan: Gv,
  teal: Xv,
  thistle: Vv,
  tomato: Hv,
  turquoise: jv,
  violet: zv,
  wheat: Yv,
  white: Wv,
  whitesmoke: qv,
  yellow: $v,
  yellowgreen: Zv
};
function Yr(i, t) {
  return t === void 0 && (t = []), t[0] = (i >> 16 & 255) / 255, t[1] = (i >> 8 & 255) / 255, t[2] = (i & 255) / 255, t;
}
function wu(i) {
  var t = i.toString(16);
  return t = "000000".substring(0, 6 - t.length) + t, "#" + t;
}
function Pu(i) {
  return typeof i == "string" && (i = Kv[i.toLowerCase()] || i, i[0] === "#" && (i = i.slice(1))), parseInt(i, 16);
}
function Jv() {
  for (var i = [], t = [], e = 0; e < 32; e++)
    i[e] = e, t[e] = e;
  i[ht.NORMAL_NPM] = ht.NORMAL, i[ht.ADD_NPM] = ht.ADD, i[ht.SCREEN_NPM] = ht.SCREEN, t[ht.NORMAL] = ht.NORMAL_NPM, t[ht.ADD] = ht.ADD_NPM, t[ht.SCREEN] = ht.SCREEN_NPM;
  var r = [];
  return r.push(t), r.push(i), r;
}
var Mu = Jv();
function Cu(i, t) {
  return Mu[t ? 1 : 0][i];
}
function Qv(i, t, e, r) {
  return e = e || new Float32Array(4), r || r === void 0 ? (e[0] = i[0] * t, e[1] = i[1] * t, e[2] = i[2] * t) : (e[0] = i[0], e[1] = i[1], e[2] = i[2]), e[3] = t, e;
}
function uo(i, t) {
  if (t === 1)
    return (t * 255 << 24) + i;
  if (t === 0)
    return 0;
  var e = i >> 16 & 255, r = i >> 8 & 255, n = i & 255;
  return e = e * t + 0.5 | 0, r = r * t + 0.5 | 0, n = n * t + 0.5 | 0, (t * 255 << 24) + (e << 16) + (r << 8) + n;
}
function Au(i, t, e, r) {
  return e = e || new Float32Array(4), e[0] = (i >> 16 & 255) / 255, e[1] = (i >> 8 & 255) / 255, e[2] = (i & 255) / 255, (r || r === void 0) && (e[0] *= t, e[1] *= t, e[2] *= t), e[3] = t, e;
}
function tm(i, t) {
  t === void 0 && (t = null);
  var e = i * 6;
  if (t = t || new Uint16Array(e), t.length !== e)
    throw new Error("Out buffer length is incorrect, got " + t.length + " and expected " + e);
  for (var r = 0, n = 0; r < e; r += 6, n += 4)
    t[r + 0] = n + 0, t[r + 1] = n + 1, t[r + 2] = n + 2, t[r + 3] = n + 0, t[r + 4] = n + 2, t[r + 5] = n + 3;
  return t;
}
function Iu(i) {
  if (i.BYTES_PER_ELEMENT === 4)
    return i instanceof Float32Array ? "Float32Array" : i instanceof Uint32Array ? "Uint32Array" : "Int32Array";
  if (i.BYTES_PER_ELEMENT === 2) {
    if (i instanceof Uint16Array)
      return "Uint16Array";
  } else if (i.BYTES_PER_ELEMENT === 1 && i instanceof Uint8Array)
    return "Uint8Array";
  return null;
}
function xn(i) {
  return i += i === 0 ? 1 : 0, --i, i |= i >>> 1, i |= i >>> 2, i |= i >>> 4, i |= i >>> 8, i |= i >>> 16, i + 1;
}
function tl(i) {
  return !(i & i - 1) && !!i;
}
function el(i) {
  var t = (i > 65535 ? 1 : 0) << 4;
  i >>>= t;
  var e = (i > 255 ? 1 : 0) << 3;
  return i >>>= e, t |= e, e = (i > 15 ? 1 : 0) << 2, i >>>= e, t |= e, e = (i > 3 ? 1 : 0) << 1, i >>>= e, t |= e, t | i >> 1;
}
function Vr(i, t, e) {
  var r = i.length, n;
  if (!(t >= r || e === 0)) {
    e = t + e > r ? r - t : e;
    var s = r - e;
    for (n = t; n < s; ++n)
      i[n] = i[n + e];
    i.length = s;
  }
}
function Xr(i) {
  return i === 0 ? 0 : i < 0 ? -1 : 1;
}
var em = 0;
function wr() {
  return ++em;
}
var rl = {};
function me(i, t, e) {
  if (e === void 0 && (e = 3), !rl[t]) {
    var r = new Error().stack;
    typeof r > "u" ? console.warn("PixiJS Deprecation Warning: ", t + `
Deprecated since v` + i) : (r = r.split(`
`).splice(e).join(`
`), console.groupCollapsed ? (console.groupCollapsed("%cPixiJS Deprecation Warning: %c%s", "color:#614108;background:#fffbe6", "font-weight:normal;color:#614108;background:#fffbe6", t + `
Deprecated since v` + i), console.warn(r), console.groupEnd()) : (console.warn("PixiJS Deprecation Warning: ", t + `
Deprecated since v` + i), console.warn(r))), rl[t] = !0;
  }
}
var il = {}, Ge = /* @__PURE__ */ Object.create(null), ar = /* @__PURE__ */ Object.create(null), nl = (
  /** @class */
  (function() {
    function i(t, e, r) {
      this.canvas = it.ADAPTER.createCanvas(), this.context = this.canvas.getContext("2d"), this.resolution = r || it.RESOLUTION, this.resize(t, e);
    }
    return i.prototype.clear = function() {
      this.context.setTransform(1, 0, 0, 1, 0, 0), this.context.clearRect(0, 0, this.canvas.width, this.canvas.height);
    }, i.prototype.resize = function(t, e) {
      this.canvas.width = Math.round(t * this.resolution), this.canvas.height = Math.round(e * this.resolution);
    }, i.prototype.destroy = function() {
      this.context = null, this.canvas = null;
    }, Object.defineProperty(i.prototype, "width", {
      /**
       * The width of the canvas buffer in pixels.
       * @member {number}
       */
      get: function() {
        return this.canvas.width;
      },
      set: function(t) {
        this.canvas.width = Math.round(t);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "height", {
      /**
       * The height of the canvas buffer in pixels.
       * @member {number}
       */
      get: function() {
        return this.canvas.height;
      },
      set: function(t) {
        this.canvas.height = Math.round(t);
      },
      enumerable: !1,
      configurable: !0
    }), i;
  })()
);
function rm(i) {
  var t = i.width, e = i.height, r = i.getContext("2d", {
    willReadFrequently: !0
  }), n = r.getImageData(0, 0, t, e), s = n.data, a = s.length, o = {
    top: null,
    left: null,
    right: null,
    bottom: null
  }, h = null, l, u, c;
  for (l = 0; l < a; l += 4)
    s[l + 3] !== 0 && (u = l / 4 % t, c = ~~(l / 4 / t), o.top === null && (o.top = c), (o.left === null || u < o.left) && (o.left = u), (o.right === null || o.right < u) && (o.right = u + 1), (o.bottom === null || o.bottom < c) && (o.bottom = c));
  return o.top !== null && (t = o.right - o.left, e = o.bottom - o.top + 1, h = r.getImageData(o.left, o.top, t, e)), {
    height: e,
    width: t,
    data: h
  };
}
var ki;
function im(i, t) {
  if (t === void 0 && (t = globalThis.location), i.indexOf("data:") === 0)
    return "";
  t = t || globalThis.location, ki || (ki = document.createElement("a")), ki.href = i;
  var e = He.parse(ki.href), r = !e.port && t.port === "" || e.port === t.port;
  return e.hostname !== t.hostname || !r || e.protocol !== t.protocol ? "anonymous" : "";
}
function bn(i, t) {
  var e = it.RETINA_PREFIX.exec(i);
  return e ? parseFloat(e[1]) : t !== void 0 ? t : 1;
}
/*!
 * @pixi/math - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/math is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
var Tn = Math.PI * 2, nm = 180 / Math.PI, sm = Math.PI / 180, kt;
(function(i) {
  i[i.POLY = 0] = "POLY", i[i.RECT = 1] = "RECT", i[i.CIRC = 2] = "CIRC", i[i.ELIP = 3] = "ELIP", i[i.RREC = 4] = "RREC";
})(kt || (kt = {}));
var bt = (
  /** @class */
  (function() {
    function i(t, e) {
      t === void 0 && (t = 0), e === void 0 && (e = 0), this.x = 0, this.y = 0, this.x = t, this.y = e;
    }
    return i.prototype.clone = function() {
      return new i(this.x, this.y);
    }, i.prototype.copyFrom = function(t) {
      return this.set(t.x, t.y), this;
    }, i.prototype.copyTo = function(t) {
      return t.set(this.x, this.y), t;
    }, i.prototype.equals = function(t) {
      return t.x === this.x && t.y === this.y;
    }, i.prototype.set = function(t, e) {
      return t === void 0 && (t = 0), e === void 0 && (e = t), this.x = t, this.y = e, this;
    }, i.prototype.toString = function() {
      return "[@pixi/math:Point x=" + this.x + " y=" + this.y + "]";
    }, i;
  })()
), Gi = [new bt(), new bt(), new bt(), new bt()], vt = (
  /** @class */
  (function() {
    function i(t, e, r, n) {
      t === void 0 && (t = 0), e === void 0 && (e = 0), r === void 0 && (r = 0), n === void 0 && (n = 0), this.x = Number(t), this.y = Number(e), this.width = Number(r), this.height = Number(n), this.type = kt.RECT;
    }
    return Object.defineProperty(i.prototype, "left", {
      /** Returns the left edge of the rectangle. */
      get: function() {
        return this.x;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "right", {
      /** Returns the right edge of the rectangle. */
      get: function() {
        return this.x + this.width;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "top", {
      /** Returns the top edge of the rectangle. */
      get: function() {
        return this.y;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "bottom", {
      /** Returns the bottom edge of the rectangle. */
      get: function() {
        return this.y + this.height;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i, "EMPTY", {
      /** A constant empty rectangle. */
      get: function() {
        return new i(0, 0, 0, 0);
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.clone = function() {
      return new i(this.x, this.y, this.width, this.height);
    }, i.prototype.copyFrom = function(t) {
      return this.x = t.x, this.y = t.y, this.width = t.width, this.height = t.height, this;
    }, i.prototype.copyTo = function(t) {
      return t.x = this.x, t.y = this.y, t.width = this.width, t.height = this.height, t;
    }, i.prototype.contains = function(t, e) {
      return this.width <= 0 || this.height <= 0 ? !1 : t >= this.x && t < this.x + this.width && e >= this.y && e < this.y + this.height;
    }, i.prototype.intersects = function(t, e) {
      if (!e) {
        var r = this.x < t.x ? t.x : this.x, n = this.right > t.right ? t.right : this.right;
        if (n <= r)
          return !1;
        var s = this.y < t.y ? t.y : this.y, a = this.bottom > t.bottom ? t.bottom : this.bottom;
        return a > s;
      }
      var o = this.left, h = this.right, l = this.top, u = this.bottom;
      if (h <= o || u <= l)
        return !1;
      var c = Gi[0].set(t.left, t.top), f = Gi[1].set(t.left, t.bottom), p = Gi[2].set(t.right, t.top), v = Gi[3].set(t.right, t.bottom);
      if (p.x <= c.x || f.y <= c.y)
        return !1;
      var m = Math.sign(e.a * e.d - e.b * e.c);
      if (m === 0 || (e.apply(c, c), e.apply(f, f), e.apply(p, p), e.apply(v, v), Math.max(c.x, f.x, p.x, v.x) <= o || Math.min(c.x, f.x, p.x, v.x) >= h || Math.max(c.y, f.y, p.y, v.y) <= l || Math.min(c.y, f.y, p.y, v.y) >= u))
        return !1;
      var d = m * (f.y - c.y), x = m * (c.x - f.x), S = d * o + x * l, C = d * h + x * l, D = d * o + x * u, y = d * h + x * u;
      if (Math.max(S, C, D, y) <= d * c.x + x * c.y || Math.min(S, C, D, y) >= d * v.x + x * v.y)
        return !1;
      var b = m * (c.y - p.y), g = m * (p.x - c.x), B = b * o + g * l, R = b * h + g * l, L = b * o + g * u, U = b * h + g * u;
      return !(Math.max(B, R, L, U) <= b * c.x + g * c.y || Math.min(B, R, L, U) >= b * v.x + g * v.y);
    }, i.prototype.pad = function(t, e) {
      return t === void 0 && (t = 0), e === void 0 && (e = t), this.x -= t, this.y -= e, this.width += t * 2, this.height += e * 2, this;
    }, i.prototype.fit = function(t) {
      var e = Math.max(this.x, t.x), r = Math.min(this.x + this.width, t.x + t.width), n = Math.max(this.y, t.y), s = Math.min(this.y + this.height, t.y + t.height);
      return this.x = e, this.width = Math.max(r - e, 0), this.y = n, this.height = Math.max(s - n, 0), this;
    }, i.prototype.ceil = function(t, e) {
      t === void 0 && (t = 1), e === void 0 && (e = 1e-3);
      var r = Math.ceil((this.x + this.width - e) * t) / t, n = Math.ceil((this.y + this.height - e) * t) / t;
      return this.x = Math.floor((this.x + e) * t) / t, this.y = Math.floor((this.y + e) * t) / t, this.width = r - this.x, this.height = n - this.y, this;
    }, i.prototype.enlarge = function(t) {
      var e = Math.min(this.x, t.x), r = Math.max(this.x + this.width, t.x + t.width), n = Math.min(this.y, t.y), s = Math.max(this.y + this.height, t.y + t.height);
      return this.x = e, this.width = r - e, this.y = n, this.height = s - n, this;
    }, i.prototype.toString = function() {
      return "[@pixi/math:Rectangle x=" + this.x + " y=" + this.y + " width=" + this.width + " height=" + this.height + "]";
    }, i;
  })()
), am = (
  /** @class */
  (function() {
    function i(t, e, r) {
      t === void 0 && (t = 0), e === void 0 && (e = 0), r === void 0 && (r = 0), this.x = t, this.y = e, this.radius = r, this.type = kt.CIRC;
    }
    return i.prototype.clone = function() {
      return new i(this.x, this.y, this.radius);
    }, i.prototype.contains = function(t, e) {
      if (this.radius <= 0)
        return !1;
      var r = this.radius * this.radius, n = this.x - t, s = this.y - e;
      return n *= n, s *= s, n + s <= r;
    }, i.prototype.getBounds = function() {
      return new vt(this.x - this.radius, this.y - this.radius, this.radius * 2, this.radius * 2);
    }, i.prototype.toString = function() {
      return "[@pixi/math:Circle x=" + this.x + " y=" + this.y + " radius=" + this.radius + "]";
    }, i;
  })()
), om = (
  /** @class */
  (function() {
    function i(t, e, r, n) {
      t === void 0 && (t = 0), e === void 0 && (e = 0), r === void 0 && (r = 0), n === void 0 && (n = 0), this.x = t, this.y = e, this.width = r, this.height = n, this.type = kt.ELIP;
    }
    return i.prototype.clone = function() {
      return new i(this.x, this.y, this.width, this.height);
    }, i.prototype.contains = function(t, e) {
      if (this.width <= 0 || this.height <= 0)
        return !1;
      var r = (t - this.x) / this.width, n = (e - this.y) / this.height;
      return r *= r, n *= n, r + n <= 1;
    }, i.prototype.getBounds = function() {
      return new vt(this.x - this.width, this.y - this.height, this.width, this.height);
    }, i.prototype.toString = function() {
      return "[@pixi/math:Ellipse x=" + this.x + " y=" + this.y + " width=" + this.width + " height=" + this.height + "]";
    }, i;
  })()
), cn = (
  /** @class */
  (function() {
    function i() {
      for (var t = arguments, e = [], r = 0; r < arguments.length; r++)
        e[r] = t[r];
      var n = Array.isArray(e[0]) ? e[0] : e;
      if (typeof n[0] != "number") {
        for (var s = [], a = 0, o = n.length; a < o; a++)
          s.push(n[a].x, n[a].y);
        n = s;
      }
      this.points = n, this.type = kt.POLY, this.closeStroke = !0;
    }
    return i.prototype.clone = function() {
      var t = this.points.slice(), e = new i(t);
      return e.closeStroke = this.closeStroke, e;
    }, i.prototype.contains = function(t, e) {
      for (var r = !1, n = this.points.length / 2, s = 0, a = n - 1; s < n; a = s++) {
        var o = this.points[s * 2], h = this.points[s * 2 + 1], l = this.points[a * 2], u = this.points[a * 2 + 1], c = h > e != u > e && t < (l - o) * ((e - h) / (u - h)) + o;
        c && (r = !r);
      }
      return r;
    }, i.prototype.toString = function() {
      return "[@pixi/math:Polygon" + ("closeStroke=" + this.closeStroke) + ("points=" + this.points.reduce(function(t, e) {
        return t + ", " + e;
      }, "") + "]");
    }, i;
  })()
), hm = (
  /** @class */
  (function() {
    function i(t, e, r, n, s) {
      t === void 0 && (t = 0), e === void 0 && (e = 0), r === void 0 && (r = 0), n === void 0 && (n = 0), s === void 0 && (s = 20), this.x = t, this.y = e, this.width = r, this.height = n, this.radius = s, this.type = kt.RREC;
    }
    return i.prototype.clone = function() {
      return new i(this.x, this.y, this.width, this.height, this.radius);
    }, i.prototype.contains = function(t, e) {
      if (this.width <= 0 || this.height <= 0)
        return !1;
      if (t >= this.x && t <= this.x + this.width && e >= this.y && e <= this.y + this.height) {
        var r = Math.max(0, Math.min(this.radius, Math.min(this.width, this.height) / 2));
        if (e >= this.y + r && e <= this.y + this.height - r || t >= this.x + r && t <= this.x + this.width - r)
          return !0;
        var n = t - (this.x + r), s = e - (this.y + r), a = r * r;
        if (n * n + s * s <= a || (n = t - (this.x + this.width - r), n * n + s * s <= a) || (s = e - (this.y + this.height - r), n * n + s * s <= a) || (n = t - (this.x + r), n * n + s * s <= a))
          return !0;
      }
      return !1;
    }, i.prototype.toString = function() {
      return "[@pixi/math:RoundedRectangle x=" + this.x + " y=" + this.y + ("width=" + this.width + " height=" + this.height + " radius=" + this.radius + "]");
    }, i;
  })()
), Tr = (
  /** @class */
  (function() {
    function i(t, e, r, n) {
      r === void 0 && (r = 0), n === void 0 && (n = 0), this._x = r, this._y = n, this.cb = t, this.scope = e;
    }
    return i.prototype.clone = function(t, e) {
      return t === void 0 && (t = this.cb), e === void 0 && (e = this.scope), new i(t, e, this._x, this._y);
    }, i.prototype.set = function(t, e) {
      return t === void 0 && (t = 0), e === void 0 && (e = t), (this._x !== t || this._y !== e) && (this._x = t, this._y = e, this.cb.call(this.scope)), this;
    }, i.prototype.copyFrom = function(t) {
      return (this._x !== t.x || this._y !== t.y) && (this._x = t.x, this._y = t.y, this.cb.call(this.scope)), this;
    }, i.prototype.copyTo = function(t) {
      return t.set(this._x, this._y), t;
    }, i.prototype.equals = function(t) {
      return t.x === this._x && t.y === this._y;
    }, i.prototype.toString = function() {
      return "[@pixi/math:ObservablePoint x=0 y=0 scope=" + this.scope + "]";
    }, Object.defineProperty(i.prototype, "x", {
      /** Position of the observable point on the x axis. */
      get: function() {
        return this._x;
      },
      set: function(t) {
        this._x !== t && (this._x = t, this.cb.call(this.scope));
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "y", {
      /** Position of the observable point on the y axis. */
      get: function() {
        return this._y;
      },
      set: function(t) {
        this._y !== t && (this._y = t, this.cb.call(this.scope));
      },
      enumerable: !1,
      configurable: !0
    }), i;
  })()
), At = (
  /** @class */
  (function() {
    function i(t, e, r, n, s, a) {
      t === void 0 && (t = 1), e === void 0 && (e = 0), r === void 0 && (r = 0), n === void 0 && (n = 1), s === void 0 && (s = 0), a === void 0 && (a = 0), this.array = null, this.a = t, this.b = e, this.c = r, this.d = n, this.tx = s, this.ty = a;
    }
    return i.prototype.fromArray = function(t) {
      this.a = t[0], this.b = t[1], this.c = t[3], this.d = t[4], this.tx = t[2], this.ty = t[5];
    }, i.prototype.set = function(t, e, r, n, s, a) {
      return this.a = t, this.b = e, this.c = r, this.d = n, this.tx = s, this.ty = a, this;
    }, i.prototype.toArray = function(t, e) {
      this.array || (this.array = new Float32Array(9));
      var r = e || this.array;
      return t ? (r[0] = this.a, r[1] = this.b, r[2] = 0, r[3] = this.c, r[4] = this.d, r[5] = 0, r[6] = this.tx, r[7] = this.ty, r[8] = 1) : (r[0] = this.a, r[1] = this.c, r[2] = this.tx, r[3] = this.b, r[4] = this.d, r[5] = this.ty, r[6] = 0, r[7] = 0, r[8] = 1), r;
    }, i.prototype.apply = function(t, e) {
      e = e || new bt();
      var r = t.x, n = t.y;
      return e.x = this.a * r + this.c * n + this.tx, e.y = this.b * r + this.d * n + this.ty, e;
    }, i.prototype.applyInverse = function(t, e) {
      e = e || new bt();
      var r = 1 / (this.a * this.d + this.c * -this.b), n = t.x, s = t.y;
      return e.x = this.d * r * n + -this.c * r * s + (this.ty * this.c - this.tx * this.d) * r, e.y = this.a * r * s + -this.b * r * n + (-this.ty * this.a + this.tx * this.b) * r, e;
    }, i.prototype.translate = function(t, e) {
      return this.tx += t, this.ty += e, this;
    }, i.prototype.scale = function(t, e) {
      return this.a *= t, this.d *= e, this.c *= t, this.b *= e, this.tx *= t, this.ty *= e, this;
    }, i.prototype.rotate = function(t) {
      var e = Math.cos(t), r = Math.sin(t), n = this.a, s = this.c, a = this.tx;
      return this.a = n * e - this.b * r, this.b = n * r + this.b * e, this.c = s * e - this.d * r, this.d = s * r + this.d * e, this.tx = a * e - this.ty * r, this.ty = a * r + this.ty * e, this;
    }, i.prototype.append = function(t) {
      var e = this.a, r = this.b, n = this.c, s = this.d;
      return this.a = t.a * e + t.b * n, this.b = t.a * r + t.b * s, this.c = t.c * e + t.d * n, this.d = t.c * r + t.d * s, this.tx = t.tx * e + t.ty * n + this.tx, this.ty = t.tx * r + t.ty * s + this.ty, this;
    }, i.prototype.setTransform = function(t, e, r, n, s, a, o, h, l) {
      return this.a = Math.cos(o + l) * s, this.b = Math.sin(o + l) * s, this.c = -Math.sin(o - h) * a, this.d = Math.cos(o - h) * a, this.tx = t - (r * this.a + n * this.c), this.ty = e - (r * this.b + n * this.d), this;
    }, i.prototype.prepend = function(t) {
      var e = this.tx;
      if (t.a !== 1 || t.b !== 0 || t.c !== 0 || t.d !== 1) {
        var r = this.a, n = this.c;
        this.a = r * t.a + this.b * t.c, this.b = r * t.b + this.b * t.d, this.c = n * t.a + this.d * t.c, this.d = n * t.b + this.d * t.d;
      }
      return this.tx = e * t.a + this.ty * t.c + t.tx, this.ty = e * t.b + this.ty * t.d + t.ty, this;
    }, i.prototype.decompose = function(t) {
      var e = this.a, r = this.b, n = this.c, s = this.d, a = t.pivot, o = -Math.atan2(-n, s), h = Math.atan2(r, e), l = Math.abs(o + h);
      return l < 1e-5 || Math.abs(Tn - l) < 1e-5 ? (t.rotation = h, t.skew.x = t.skew.y = 0) : (t.rotation = 0, t.skew.x = o, t.skew.y = h), t.scale.x = Math.sqrt(e * e + r * r), t.scale.y = Math.sqrt(n * n + s * s), t.position.x = this.tx + (a.x * e + a.y * n), t.position.y = this.ty + (a.x * r + a.y * s), t;
    }, i.prototype.invert = function() {
      var t = this.a, e = this.b, r = this.c, n = this.d, s = this.tx, a = t * n - e * r;
      return this.a = n / a, this.b = -e / a, this.c = -r / a, this.d = t / a, this.tx = (r * this.ty - n * s) / a, this.ty = -(t * this.ty - e * s) / a, this;
    }, i.prototype.identity = function() {
      return this.a = 1, this.b = 0, this.c = 0, this.d = 1, this.tx = 0, this.ty = 0, this;
    }, i.prototype.clone = function() {
      var t = new i();
      return t.a = this.a, t.b = this.b, t.c = this.c, t.d = this.d, t.tx = this.tx, t.ty = this.ty, t;
    }, i.prototype.copyTo = function(t) {
      return t.a = this.a, t.b = this.b, t.c = this.c, t.d = this.d, t.tx = this.tx, t.ty = this.ty, t;
    }, i.prototype.copyFrom = function(t) {
      return this.a = t.a, this.b = t.b, this.c = t.c, this.d = t.d, this.tx = t.tx, this.ty = t.ty, this;
    }, i.prototype.toString = function() {
      return "[@pixi/math:Matrix a=" + this.a + " b=" + this.b + " c=" + this.c + " d=" + this.d + " tx=" + this.tx + " ty=" + this.ty + "]";
    }, Object.defineProperty(i, "IDENTITY", {
      /**
       * A default (identity) matrix
       * @readonly
       */
      get: function() {
        return new i();
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i, "TEMP_MATRIX", {
      /**
       * A temp matrix
       * @readonly
       */
      get: function() {
        return new i();
      },
      enumerable: !1,
      configurable: !0
    }), i;
  })()
), pr = [1, 1, 0, -1, -1, -1, 0, 1, 1, 1, 0, -1, -1, -1, 0, 1], vr = [0, 1, 1, 1, 0, -1, -1, -1, 0, 1, 1, 1, 0, -1, -1, -1], mr = [0, -1, -1, -1, 0, 1, 1, 1, 0, 1, 1, 1, 0, -1, -1, -1], gr = [1, 1, 0, -1, -1, -1, 0, 1, -1, -1, 0, 1, 1, 1, 0, -1], Ea = [], Ru = [], Xi = Math.sign;
function lm() {
  for (var i = 0; i < 16; i++) {
    var t = [];
    Ea.push(t);
    for (var e = 0; e < 16; e++)
      for (var r = Xi(pr[i] * pr[e] + mr[i] * vr[e]), n = Xi(vr[i] * pr[e] + gr[i] * vr[e]), s = Xi(pr[i] * mr[e] + mr[i] * gr[e]), a = Xi(vr[i] * mr[e] + gr[i] * gr[e]), o = 0; o < 16; o++)
        if (pr[o] === r && vr[o] === n && mr[o] === s && gr[o] === a) {
          t.push(o);
          break;
        }
  }
  for (var i = 0; i < 16; i++) {
    var h = new At();
    h.set(pr[i], vr[i], mr[i], gr[i], 0, 0), Ru.push(h);
  }
}
lm();
var Pt = {
  /**
   * | Rotation | Direction |
   * |----------|-----------|
   * | 0°       | East      |
   * @memberof PIXI.groupD8
   * @constant {PIXI.GD8Symmetry}
   */
  E: 0,
  /**
   * | Rotation | Direction |
   * |----------|-----------|
   * | 45°↻     | Southeast |
   * @memberof PIXI.groupD8
   * @constant {PIXI.GD8Symmetry}
   */
  SE: 1,
  /**
   * | Rotation | Direction |
   * |----------|-----------|
   * | 90°↻     | South     |
   * @memberof PIXI.groupD8
   * @constant {PIXI.GD8Symmetry}
   */
  S: 2,
  /**
   * | Rotation | Direction |
   * |----------|-----------|
   * | 135°↻    | Southwest |
   * @memberof PIXI.groupD8
   * @constant {PIXI.GD8Symmetry}
   */
  SW: 3,
  /**
   * | Rotation | Direction |
   * |----------|-----------|
   * | 180°     | West      |
   * @memberof PIXI.groupD8
   * @constant {PIXI.GD8Symmetry}
   */
  W: 4,
  /**
   * | Rotation    | Direction    |
   * |-------------|--------------|
   * | -135°/225°↻ | Northwest    |
   * @memberof PIXI.groupD8
   * @constant {PIXI.GD8Symmetry}
   */
  NW: 5,
  /**
   * | Rotation    | Direction    |
   * |-------------|--------------|
   * | -90°/270°↻  | North        |
   * @memberof PIXI.groupD8
   * @constant {PIXI.GD8Symmetry}
   */
  N: 6,
  /**
   * | Rotation    | Direction    |
   * |-------------|--------------|
   * | -45°/315°↻  | Northeast    |
   * @memberof PIXI.groupD8
   * @constant {PIXI.GD8Symmetry}
   */
  NE: 7,
  /**
   * Reflection about Y-axis.
   * @memberof PIXI.groupD8
   * @constant {PIXI.GD8Symmetry}
   */
  MIRROR_VERTICAL: 8,
  /**
   * Reflection about the main diagonal.
   * @memberof PIXI.groupD8
   * @constant {PIXI.GD8Symmetry}
   */
  MAIN_DIAGONAL: 10,
  /**
   * Reflection about X-axis.
   * @memberof PIXI.groupD8
   * @constant {PIXI.GD8Symmetry}
   */
  MIRROR_HORIZONTAL: 12,
  /**
   * Reflection about reverse diagonal.
   * @memberof PIXI.groupD8
   * @constant {PIXI.GD8Symmetry}
   */
  REVERSE_DIAGONAL: 14,
  /**
   * @memberof PIXI.groupD8
   * @param {PIXI.GD8Symmetry} ind - sprite rotation angle.
   * @returns {PIXI.GD8Symmetry} The X-component of the U-axis
   *    after rotating the axes.
   */
  uX: function(i) {
    return pr[i];
  },
  /**
   * @memberof PIXI.groupD8
   * @param {PIXI.GD8Symmetry} ind - sprite rotation angle.
   * @returns {PIXI.GD8Symmetry} The Y-component of the U-axis
   *    after rotating the axes.
   */
  uY: function(i) {
    return vr[i];
  },
  /**
   * @memberof PIXI.groupD8
   * @param {PIXI.GD8Symmetry} ind - sprite rotation angle.
   * @returns {PIXI.GD8Symmetry} The X-component of the V-axis
   *    after rotating the axes.
   */
  vX: function(i) {
    return mr[i];
  },
  /**
   * @memberof PIXI.groupD8
   * @param {PIXI.GD8Symmetry} ind - sprite rotation angle.
   * @returns {PIXI.GD8Symmetry} The Y-component of the V-axis
   *    after rotating the axes.
   */
  vY: function(i) {
    return gr[i];
  },
  /**
   * @memberof PIXI.groupD8
   * @param {PIXI.GD8Symmetry} rotation - symmetry whose opposite
   *   is needed. Only rotations have opposite symmetries while
   *   reflections don't.
   * @returns {PIXI.GD8Symmetry} The opposite symmetry of `rotation`
   */
  inv: function(i) {
    return i & 8 ? i & 15 : -i & 7;
  },
  /**
   * Composes the two D8 operations.
   *
   * Taking `^` as reflection:
   *
   * |       | E=0 | S=2 | W=4 | N=6 | E^=8 | S^=10 | W^=12 | N^=14 |
   * |-------|-----|-----|-----|-----|------|-------|-------|-------|
   * | E=0   | E   | S   | W   | N   | E^   | S^    | W^    | N^    |
   * | S=2   | S   | W   | N   | E   | S^   | W^    | N^    | E^    |
   * | W=4   | W   | N   | E   | S   | W^   | N^    | E^    | S^    |
   * | N=6   | N   | E   | S   | W   | N^   | E^    | S^    | W^    |
   * | E^=8  | E^  | N^  | W^  | S^  | E    | N     | W     | S     |
   * | S^=10 | S^  | E^  | N^  | W^  | S    | E     | N     | W     |
   * | W^=12 | W^  | S^  | E^  | N^  | W    | S     | E     | N     |
   * | N^=14 | N^  | W^  | S^  | E^  | N    | W     | S     | E     |
   *
   * [This is a Cayley table]{@link https://en.wikipedia.org/wiki/Cayley_table}
   * @memberof PIXI.groupD8
   * @param {PIXI.GD8Symmetry} rotationSecond - Second operation, which
   *   is the row in the above cayley table.
   * @param {PIXI.GD8Symmetry} rotationFirst - First operation, which
   *   is the column in the above cayley table.
   * @returns {PIXI.GD8Symmetry} Composed operation
   */
  add: function(i, t) {
    return Ea[i][t];
  },
  /**
   * Reverse of `add`.
   * @memberof PIXI.groupD8
   * @param {PIXI.GD8Symmetry} rotationSecond - Second operation
   * @param {PIXI.GD8Symmetry} rotationFirst - First operation
   * @returns {PIXI.GD8Symmetry} Result
   */
  sub: function(i, t) {
    return Ea[i][Pt.inv(t)];
  },
  /**
   * Adds 180 degrees to rotation, which is a commutative
   * operation.
   * @memberof PIXI.groupD8
   * @param {number} rotation - The number to rotate.
   * @returns {number} Rotated number
   */
  rotate180: function(i) {
    return i ^ 4;
  },
  /**
   * Checks if the rotation angle is vertical, i.e. south
   * or north. It doesn't work for reflections.
   * @memberof PIXI.groupD8
   * @param {PIXI.GD8Symmetry} rotation - The number to check.
   * @returns {boolean} Whether or not the direction is vertical
   */
  isVertical: function(i) {
    return (i & 3) === 2;
  },
  /**
   * Approximates the vector `V(dx,dy)` into one of the
   * eight directions provided by `groupD8`.
   * @memberof PIXI.groupD8
   * @param {number} dx - X-component of the vector
   * @param {number} dy - Y-component of the vector
   * @returns {PIXI.GD8Symmetry} Approximation of the vector into
   *  one of the eight symmetries.
   */
  byDirection: function(i, t) {
    return Math.abs(i) * 2 <= Math.abs(t) ? t >= 0 ? Pt.S : Pt.N : Math.abs(t) * 2 <= Math.abs(i) ? i > 0 ? Pt.E : Pt.W : t > 0 ? i > 0 ? Pt.SE : Pt.SW : i > 0 ? Pt.NE : Pt.NW;
  },
  /**
   * Helps sprite to compensate texture packer rotation.
   * @memberof PIXI.groupD8
   * @param {PIXI.Matrix} matrix - sprite world matrix
   * @param {PIXI.GD8Symmetry} rotation - The rotation factor to use.
   * @param {number} tx - sprite anchoring
   * @param {number} ty - sprite anchoring
   */
  matrixAppendRotationInv: function(i, t, e, r) {
    e === void 0 && (e = 0), r === void 0 && (r = 0);
    var n = Ru[Pt.inv(t)];
    n.tx = e, n.ty = r, i.append(n);
  }
}, co = (
  /** @class */
  (function() {
    function i() {
      this.worldTransform = new At(), this.localTransform = new At(), this.position = new Tr(this.onChange, this, 0, 0), this.scale = new Tr(this.onChange, this, 1, 1), this.pivot = new Tr(this.onChange, this, 0, 0), this.skew = new Tr(this.updateSkew, this, 0, 0), this._rotation = 0, this._cx = 1, this._sx = 0, this._cy = 0, this._sy = 1, this._localID = 0, this._currentLocalID = 0, this._worldID = 0, this._parentID = 0;
    }
    return i.prototype.onChange = function() {
      this._localID++;
    }, i.prototype.updateSkew = function() {
      this._cx = Math.cos(this._rotation + this.skew.y), this._sx = Math.sin(this._rotation + this.skew.y), this._cy = -Math.sin(this._rotation - this.skew.x), this._sy = Math.cos(this._rotation - this.skew.x), this._localID++;
    }, i.prototype.toString = function() {
      return "[@pixi/math:Transform " + ("position=(" + this.position.x + ", " + this.position.y + ") ") + ("rotation=" + this.rotation + " ") + ("scale=(" + this.scale.x + ", " + this.scale.y + ") ") + ("skew=(" + this.skew.x + ", " + this.skew.y + ") ") + "]";
    }, i.prototype.updateLocalTransform = function() {
      var t = this.localTransform;
      this._localID !== this._currentLocalID && (t.a = this._cx * this.scale.x, t.b = this._sx * this.scale.x, t.c = this._cy * this.scale.y, t.d = this._sy * this.scale.y, t.tx = this.position.x - (this.pivot.x * t.a + this.pivot.y * t.c), t.ty = this.position.y - (this.pivot.x * t.b + this.pivot.y * t.d), this._currentLocalID = this._localID, this._parentID = -1);
    }, i.prototype.updateTransform = function(t) {
      var e = this.localTransform;
      if (this._localID !== this._currentLocalID && (e.a = this._cx * this.scale.x, e.b = this._sx * this.scale.x, e.c = this._cy * this.scale.y, e.d = this._sy * this.scale.y, e.tx = this.position.x - (this.pivot.x * e.a + this.pivot.y * e.c), e.ty = this.position.y - (this.pivot.x * e.b + this.pivot.y * e.d), this._currentLocalID = this._localID, this._parentID = -1), this._parentID !== t._worldID) {
        var r = t.worldTransform, n = this.worldTransform;
        n.a = e.a * r.a + e.b * r.c, n.b = e.a * r.b + e.b * r.d, n.c = e.c * r.a + e.d * r.c, n.d = e.c * r.b + e.d * r.d, n.tx = e.tx * r.a + e.ty * r.c + r.tx, n.ty = e.tx * r.b + e.ty * r.d + r.ty, this._parentID = t._worldID, this._worldID++;
      }
    }, i.prototype.setFromMatrix = function(t) {
      t.decompose(this), this._localID++;
    }, Object.defineProperty(i.prototype, "rotation", {
      /** The rotation of the object in radians. */
      get: function() {
        return this._rotation;
      },
      set: function(t) {
        this._rotation !== t && (this._rotation = t, this.updateSkew());
      },
      enumerable: !1,
      configurable: !0
    }), i.IDENTITY = new i(), i;
  })()
);
/*!
 * @pixi/display - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/display is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
it.SORTABLE_CHILDREN = !1;
var En = (
  /** @class */
  (function() {
    function i() {
      this.minX = 1 / 0, this.minY = 1 / 0, this.maxX = -1 / 0, this.maxY = -1 / 0, this.rect = null, this.updateID = -1;
    }
    return i.prototype.isEmpty = function() {
      return this.minX > this.maxX || this.minY > this.maxY;
    }, i.prototype.clear = function() {
      this.minX = 1 / 0, this.minY = 1 / 0, this.maxX = -1 / 0, this.maxY = -1 / 0;
    }, i.prototype.getRectangle = function(t) {
      return this.minX > this.maxX || this.minY > this.maxY ? vt.EMPTY : (t = t || new vt(0, 0, 1, 1), t.x = this.minX, t.y = this.minY, t.width = this.maxX - this.minX, t.height = this.maxY - this.minY, t);
    }, i.prototype.addPoint = function(t) {
      this.minX = Math.min(this.minX, t.x), this.maxX = Math.max(this.maxX, t.x), this.minY = Math.min(this.minY, t.y), this.maxY = Math.max(this.maxY, t.y);
    }, i.prototype.addPointMatrix = function(t, e) {
      var r = t.a, n = t.b, s = t.c, a = t.d, o = t.tx, h = t.ty, l = r * e.x + s * e.y + o, u = n * e.x + a * e.y + h;
      this.minX = Math.min(this.minX, l), this.maxX = Math.max(this.maxX, l), this.minY = Math.min(this.minY, u), this.maxY = Math.max(this.maxY, u);
    }, i.prototype.addQuad = function(t) {
      var e = this.minX, r = this.minY, n = this.maxX, s = this.maxY, a = t[0], o = t[1];
      e = a < e ? a : e, r = o < r ? o : r, n = a > n ? a : n, s = o > s ? o : s, a = t[2], o = t[3], e = a < e ? a : e, r = o < r ? o : r, n = a > n ? a : n, s = o > s ? o : s, a = t[4], o = t[5], e = a < e ? a : e, r = o < r ? o : r, n = a > n ? a : n, s = o > s ? o : s, a = t[6], o = t[7], e = a < e ? a : e, r = o < r ? o : r, n = a > n ? a : n, s = o > s ? o : s, this.minX = e, this.minY = r, this.maxX = n, this.maxY = s;
    }, i.prototype.addFrame = function(t, e, r, n, s) {
      this.addFrameMatrix(t.worldTransform, e, r, n, s);
    }, i.prototype.addFrameMatrix = function(t, e, r, n, s) {
      var a = t.a, o = t.b, h = t.c, l = t.d, u = t.tx, c = t.ty, f = this.minX, p = this.minY, v = this.maxX, m = this.maxY, d = a * e + h * r + u, x = o * e + l * r + c;
      f = d < f ? d : f, p = x < p ? x : p, v = d > v ? d : v, m = x > m ? x : m, d = a * n + h * r + u, x = o * n + l * r + c, f = d < f ? d : f, p = x < p ? x : p, v = d > v ? d : v, m = x > m ? x : m, d = a * e + h * s + u, x = o * e + l * s + c, f = d < f ? d : f, p = x < p ? x : p, v = d > v ? d : v, m = x > m ? x : m, d = a * n + h * s + u, x = o * n + l * s + c, f = d < f ? d : f, p = x < p ? x : p, v = d > v ? d : v, m = x > m ? x : m, this.minX = f, this.minY = p, this.maxX = v, this.maxY = m;
    }, i.prototype.addVertexData = function(t, e, r) {
      for (var n = this.minX, s = this.minY, a = this.maxX, o = this.maxY, h = e; h < r; h += 2) {
        var l = t[h], u = t[h + 1];
        n = l < n ? l : n, s = u < s ? u : s, a = l > a ? l : a, o = u > o ? u : o;
      }
      this.minX = n, this.minY = s, this.maxX = a, this.maxY = o;
    }, i.prototype.addVertices = function(t, e, r, n) {
      this.addVerticesMatrix(t.worldTransform, e, r, n);
    }, i.prototype.addVerticesMatrix = function(t, e, r, n, s, a) {
      s === void 0 && (s = 0), a === void 0 && (a = s);
      for (var o = t.a, h = t.b, l = t.c, u = t.d, c = t.tx, f = t.ty, p = this.minX, v = this.minY, m = this.maxX, d = this.maxY, x = r; x < n; x += 2) {
        var S = e[x], C = e[x + 1], D = o * S + l * C + c, y = u * C + h * S + f;
        p = Math.min(p, D - s), m = Math.max(m, D + s), v = Math.min(v, y - a), d = Math.max(d, y + a);
      }
      this.minX = p, this.minY = v, this.maxX = m, this.maxY = d;
    }, i.prototype.addBounds = function(t) {
      var e = this.minX, r = this.minY, n = this.maxX, s = this.maxY;
      this.minX = t.minX < e ? t.minX : e, this.minY = t.minY < r ? t.minY : r, this.maxX = t.maxX > n ? t.maxX : n, this.maxY = t.maxY > s ? t.maxY : s;
    }, i.prototype.addBoundsMask = function(t, e) {
      var r = t.minX > e.minX ? t.minX : e.minX, n = t.minY > e.minY ? t.minY : e.minY, s = t.maxX < e.maxX ? t.maxX : e.maxX, a = t.maxY < e.maxY ? t.maxY : e.maxY;
      if (r <= s && n <= a) {
        var o = this.minX, h = this.minY, l = this.maxX, u = this.maxY;
        this.minX = r < o ? r : o, this.minY = n < h ? n : h, this.maxX = s > l ? s : l, this.maxY = a > u ? a : u;
      }
    }, i.prototype.addBoundsMatrix = function(t, e) {
      this.addFrameMatrix(e, t.minX, t.minY, t.maxX, t.maxY);
    }, i.prototype.addBoundsArea = function(t, e) {
      var r = t.minX > e.x ? t.minX : e.x, n = t.minY > e.y ? t.minY : e.y, s = t.maxX < e.x + e.width ? t.maxX : e.x + e.width, a = t.maxY < e.y + e.height ? t.maxY : e.y + e.height;
      if (r <= s && n <= a) {
        var o = this.minX, h = this.minY, l = this.maxX, u = this.maxY;
        this.minX = r < o ? r : o, this.minY = n < h ? n : h, this.maxX = s > l ? s : l, this.maxY = a > u ? a : u;
      }
    }, i.prototype.pad = function(t, e) {
      t === void 0 && (t = 0), e === void 0 && (e = t), this.isEmpty() || (this.minX -= t, this.maxX += t, this.minY -= e, this.maxY += e);
    }, i.prototype.addFramePad = function(t, e, r, n, s, a) {
      t -= s, e -= a, r += s, n += a, this.minX = this.minX < t ? this.minX : t, this.maxX = this.maxX > r ? this.maxX : r, this.minY = this.minY < e ? this.minY : e, this.maxY = this.maxY > n ? this.maxY : n;
    }, i;
  })()
);
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Sa = function(i, t) {
  return Sa = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Sa(i, t);
};
function fo(i, t) {
  Sa(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var Dt = (
  /** @class */
  (function(i) {
    fo(t, i);
    function t() {
      var e = i.call(this) || this;
      return e.tempDisplayObjectParent = null, e.transform = new co(), e.alpha = 1, e.visible = !0, e.renderable = !0, e.cullable = !1, e.cullArea = null, e.parent = null, e.worldAlpha = 1, e._lastSortedIndex = 0, e._zIndex = 0, e.filterArea = null, e.filters = null, e._enabledFilters = null, e._bounds = new En(), e._localBounds = null, e._boundsID = 0, e._boundsRect = null, e._localBoundsRect = null, e._mask = null, e._maskRefCount = 0, e._destroyed = !1, e.isSprite = !1, e.isMask = !1, e;
    }
    return t.mixin = function(e) {
      for (var r = Object.keys(e), n = 0; n < r.length; ++n) {
        var s = r[n];
        Object.defineProperty(t.prototype, s, Object.getOwnPropertyDescriptor(e, s));
      }
    }, Object.defineProperty(t.prototype, "destroyed", {
      /**
       * Fired when this DisplayObject is added to a Container.
       * @instance
       * @event added
       * @param {PIXI.Container} container - The container added to.
       */
      /**
       * Fired when this DisplayObject is removed from a Container.
       * @instance
       * @event removed
       * @param {PIXI.Container} container - The container removed from.
       */
      /**
       * Fired when this DisplayObject is destroyed. This event is emitted once
       * destroy is finished.
       * @instance
       * @event destroyed
       */
      /** Readonly flag for destroyed display objects. */
      get: function() {
        return this._destroyed;
      },
      enumerable: !1,
      configurable: !0
    }), t.prototype._recursivePostUpdateTransform = function() {
      this.parent ? (this.parent._recursivePostUpdateTransform(), this.transform.updateTransform(this.parent.transform)) : this.transform.updateTransform(this._tempDisplayObjectParent.transform);
    }, t.prototype.updateTransform = function() {
      this._boundsID++, this.transform.updateTransform(this.parent.transform), this.worldAlpha = this.alpha * this.parent.worldAlpha;
    }, t.prototype.getBounds = function(e, r) {
      return e || (this.parent ? (this._recursivePostUpdateTransform(), this.updateTransform()) : (this.parent = this._tempDisplayObjectParent, this.updateTransform(), this.parent = null)), this._bounds.updateID !== this._boundsID && (this.calculateBounds(), this._bounds.updateID = this._boundsID), r || (this._boundsRect || (this._boundsRect = new vt()), r = this._boundsRect), this._bounds.getRectangle(r);
    }, t.prototype.getLocalBounds = function(e) {
      e || (this._localBoundsRect || (this._localBoundsRect = new vt()), e = this._localBoundsRect), this._localBounds || (this._localBounds = new En());
      var r = this.transform, n = this.parent;
      this.parent = null, this.transform = this._tempDisplayObjectParent.transform;
      var s = this._bounds, a = this._boundsID;
      this._bounds = this._localBounds;
      var o = this.getBounds(!1, e);
      return this.parent = n, this.transform = r, this._bounds = s, this._bounds.updateID += this._boundsID - a, o;
    }, t.prototype.toGlobal = function(e, r, n) {
      return n === void 0 && (n = !1), n || (this._recursivePostUpdateTransform(), this.parent ? this.displayObjectUpdateTransform() : (this.parent = this._tempDisplayObjectParent, this.displayObjectUpdateTransform(), this.parent = null)), this.worldTransform.apply(e, r);
    }, t.prototype.toLocal = function(e, r, n, s) {
      return r && (e = r.toGlobal(e, n, s)), s || (this._recursivePostUpdateTransform(), this.parent ? this.displayObjectUpdateTransform() : (this.parent = this._tempDisplayObjectParent, this.displayObjectUpdateTransform(), this.parent = null)), this.worldTransform.applyInverse(e, n);
    }, t.prototype.setParent = function(e) {
      if (!e || !e.addChild)
        throw new Error("setParent: Argument must be a Container");
      return e.addChild(this), e;
    }, t.prototype.setTransform = function(e, r, n, s, a, o, h, l, u) {
      return e === void 0 && (e = 0), r === void 0 && (r = 0), n === void 0 && (n = 1), s === void 0 && (s = 1), a === void 0 && (a = 0), o === void 0 && (o = 0), h === void 0 && (h = 0), l === void 0 && (l = 0), u === void 0 && (u = 0), this.position.x = e, this.position.y = r, this.scale.x = n || 1, this.scale.y = s || 1, this.rotation = a, this.skew.x = o, this.skew.y = h, this.pivot.x = l, this.pivot.y = u, this;
    }, t.prototype.destroy = function(e) {
      this.parent && this.parent.removeChild(this), this._destroyed = !0, this.transform = null, this.parent = null, this._bounds = null, this.mask = null, this.cullArea = null, this.filters = null, this.filterArea = null, this.hitArea = null, this.interactive = !1, this.interactiveChildren = !1, this.emit("destroyed"), this.removeAllListeners();
    }, Object.defineProperty(t.prototype, "_tempDisplayObjectParent", {
      /**
       * @protected
       * @member {PIXI.Container}
       */
      get: function() {
        return this.tempDisplayObjectParent === null && (this.tempDisplayObjectParent = new Ou()), this.tempDisplayObjectParent;
      },
      enumerable: !1,
      configurable: !0
    }), t.prototype.enableTempParent = function() {
      var e = this.parent;
      return this.parent = this._tempDisplayObjectParent, e;
    }, t.prototype.disableTempParent = function(e) {
      this.parent = e;
    }, Object.defineProperty(t.prototype, "x", {
      /**
       * The position of the displayObject on the x axis relative to the local coordinates of the parent.
       * An alias to position.x
       */
      get: function() {
        return this.position.x;
      },
      set: function(e) {
        this.transform.position.x = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "y", {
      /**
       * The position of the displayObject on the y axis relative to the local coordinates of the parent.
       * An alias to position.y
       */
      get: function() {
        return this.position.y;
      },
      set: function(e) {
        this.transform.position.y = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "worldTransform", {
      /**
       * Current transform of the object based on world (parent) factors.
       * @readonly
       */
      get: function() {
        return this.transform.worldTransform;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "localTransform", {
      /**
       * Current transform of the object based on local factors: position, scale, other stuff.
       * @readonly
       */
      get: function() {
        return this.transform.localTransform;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "position", {
      /**
       * The coordinate of the object relative to the local coordinates of the parent.
       * @since 4.0.0
       */
      get: function() {
        return this.transform.position;
      },
      set: function(e) {
        this.transform.position.copyFrom(e);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "scale", {
      /**
       * The scale factors of this object along the local coordinate axes.
       *
       * The default scale is (1, 1).
       * @since 4.0.0
       */
      get: function() {
        return this.transform.scale;
      },
      set: function(e) {
        this.transform.scale.copyFrom(e);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "pivot", {
      /**
       * The center of rotation, scaling, and skewing for this display object in its local space. The `position`
       * is the projection of `pivot` in the parent's local space.
       *
       * By default, the pivot is the origin (0, 0).
       * @since 4.0.0
       */
      get: function() {
        return this.transform.pivot;
      },
      set: function(e) {
        this.transform.pivot.copyFrom(e);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "skew", {
      /**
       * The skew factor for the object in radians.
       * @since 4.0.0
       */
      get: function() {
        return this.transform.skew;
      },
      set: function(e) {
        this.transform.skew.copyFrom(e);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "rotation", {
      /**
       * The rotation of the object in radians.
       * 'rotation' and 'angle' have the same effect on a display object; rotation is in radians, angle is in degrees.
       */
      get: function() {
        return this.transform.rotation;
      },
      set: function(e) {
        this.transform.rotation = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "angle", {
      /**
       * The angle of the object in degrees.
       * 'rotation' and 'angle' have the same effect on a display object; rotation is in radians, angle is in degrees.
       */
      get: function() {
        return this.transform.rotation * nm;
      },
      set: function(e) {
        this.transform.rotation = e * sm;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "zIndex", {
      /**
       * The zIndex of the displayObject.
       *
       * If a container has the sortableChildren property set to true, children will be automatically
       * sorted by zIndex value; a higher value will mean it will be moved towards the end of the array,
       * and thus rendered on top of other display objects within the same container.
       * @see PIXI.Container#sortableChildren
       */
      get: function() {
        return this._zIndex;
      },
      set: function(e) {
        this._zIndex = e, this.parent && (this.parent.sortDirty = !0);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "worldVisible", {
      /**
       * Indicates if the object is globally visible.
       * @readonly
       */
      get: function() {
        var e = this;
        do {
          if (!e.visible)
            return !1;
          e = e.parent;
        } while (e);
        return !0;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "mask", {
      /**
       * Sets a mask for the displayObject. A mask is an object that limits the visibility of an
       * object to the shape of the mask applied to it. In PixiJS a regular mask must be a
       * {@link PIXI.Graphics} or a {@link PIXI.Sprite} object. This allows for much faster masking in canvas as it
       * utilities shape clipping. Furthermore, a mask of an object must be in the subtree of its parent.
       * Otherwise, `getLocalBounds` may calculate incorrect bounds, which makes the container's width and height wrong.
       * To remove a mask, set this property to `null`.
       *
       * For sprite mask both alpha and red channel are used. Black mask is the same as transparent mask.
       * @example
       * const graphics = new PIXI.Graphics();
       * graphics.beginFill(0xFF3300);
       * graphics.drawRect(50, 250, 100, 100);
       * graphics.endFill();
       *
       * const sprite = new PIXI.Sprite(texture);
       * sprite.mask = graphics;
       * @todo At the moment, PIXI.CanvasRenderer doesn't support PIXI.Sprite as mask.
       */
      get: function() {
        return this._mask;
      },
      set: function(e) {
        if (this._mask !== e) {
          if (this._mask) {
            var r = this._mask.isMaskData ? this._mask.maskObject : this._mask;
            r && (r._maskRefCount--, r._maskRefCount === 0 && (r.renderable = !0, r.isMask = !1));
          }
          if (this._mask = e, this._mask) {
            var r = this._mask.isMaskData ? this._mask.maskObject : this._mask;
            r && (r._maskRefCount === 0 && (r.renderable = !1, r.isMask = !0), r._maskRefCount++);
          }
        }
      },
      enumerable: !1,
      configurable: !0
    }), t;
  })(ir)
), Ou = (
  /** @class */
  (function(i) {
    fo(t, i);
    function t() {
      var e = i !== null && i.apply(this, arguments) || this;
      return e.sortDirty = null, e;
    }
    return t;
  })(Dt)
);
Dt.prototype.displayObjectUpdateTransform = Dt.prototype.updateTransform;
function um(i, t) {
  return i.zIndex === t.zIndex ? i._lastSortedIndex - t._lastSortedIndex : i.zIndex - t.zIndex;
}
var _e = (
  /** @class */
  (function(i) {
    fo(t, i);
    function t() {
      var e = i.call(this) || this;
      return e.children = [], e.sortableChildren = it.SORTABLE_CHILDREN, e.sortDirty = !1, e;
    }
    return t.prototype.onChildrenChange = function(e) {
    }, t.prototype.addChild = function() {
      for (var e = arguments, r = [], n = 0; n < arguments.length; n++)
        r[n] = e[n];
      if (r.length > 1)
        for (var s = 0; s < r.length; s++)
          this.addChild(r[s]);
      else {
        var a = r[0];
        a.parent && a.parent.removeChild(a), a.parent = this, this.sortDirty = !0, a.transform._parentID = -1, this.children.push(a), this._boundsID++, this.onChildrenChange(this.children.length - 1), this.emit("childAdded", a, this, this.children.length - 1), a.emit("added", this);
      }
      return r[0];
    }, t.prototype.addChildAt = function(e, r) {
      if (r < 0 || r > this.children.length)
        throw new Error(e + "addChildAt: The index " + r + " supplied is out of bounds " + this.children.length);
      return e.parent && e.parent.removeChild(e), e.parent = this, this.sortDirty = !0, e.transform._parentID = -1, this.children.splice(r, 0, e), this._boundsID++, this.onChildrenChange(r), e.emit("added", this), this.emit("childAdded", e, this, r), e;
    }, t.prototype.swapChildren = function(e, r) {
      if (e !== r) {
        var n = this.getChildIndex(e), s = this.getChildIndex(r);
        this.children[n] = r, this.children[s] = e, this.onChildrenChange(n < s ? n : s);
      }
    }, t.prototype.getChildIndex = function(e) {
      var r = this.children.indexOf(e);
      if (r === -1)
        throw new Error("The supplied DisplayObject must be a child of the caller");
      return r;
    }, t.prototype.setChildIndex = function(e, r) {
      if (r < 0 || r >= this.children.length)
        throw new Error("The index " + r + " supplied is out of bounds " + this.children.length);
      var n = this.getChildIndex(e);
      Vr(this.children, n, 1), this.children.splice(r, 0, e), this.onChildrenChange(r);
    }, t.prototype.getChildAt = function(e) {
      if (e < 0 || e >= this.children.length)
        throw new Error("getChildAt: Index (" + e + ") does not exist.");
      return this.children[e];
    }, t.prototype.removeChild = function() {
      for (var e = arguments, r = [], n = 0; n < arguments.length; n++)
        r[n] = e[n];
      if (r.length > 1)
        for (var s = 0; s < r.length; s++)
          this.removeChild(r[s]);
      else {
        var a = r[0], o = this.children.indexOf(a);
        if (o === -1)
          return null;
        a.parent = null, a.transform._parentID = -1, Vr(this.children, o, 1), this._boundsID++, this.onChildrenChange(o), a.emit("removed", this), this.emit("childRemoved", a, this, o);
      }
      return r[0];
    }, t.prototype.removeChildAt = function(e) {
      var r = this.getChildAt(e);
      return r.parent = null, r.transform._parentID = -1, Vr(this.children, e, 1), this._boundsID++, this.onChildrenChange(e), r.emit("removed", this), this.emit("childRemoved", r, this, e), r;
    }, t.prototype.removeChildren = function(e, r) {
      e === void 0 && (e = 0), r === void 0 && (r = this.children.length);
      var n = e, s = r, a = s - n, o;
      if (a > 0 && a <= s) {
        o = this.children.splice(n, a);
        for (var h = 0; h < o.length; ++h)
          o[h].parent = null, o[h].transform && (o[h].transform._parentID = -1);
        this._boundsID++, this.onChildrenChange(e);
        for (var h = 0; h < o.length; ++h)
          o[h].emit("removed", this), this.emit("childRemoved", o[h], this, h);
        return o;
      } else if (a === 0 && this.children.length === 0)
        return [];
      throw new RangeError("removeChildren: numeric values are outside the acceptable range.");
    }, t.prototype.sortChildren = function() {
      for (var e = !1, r = 0, n = this.children.length; r < n; ++r) {
        var s = this.children[r];
        s._lastSortedIndex = r, !e && s.zIndex !== 0 && (e = !0);
      }
      e && this.children.length > 1 && this.children.sort(um), this.sortDirty = !1;
    }, t.prototype.updateTransform = function() {
      this.sortableChildren && this.sortDirty && this.sortChildren(), this._boundsID++, this.transform.updateTransform(this.parent.transform), this.worldAlpha = this.alpha * this.parent.worldAlpha;
      for (var e = 0, r = this.children.length; e < r; ++e) {
        var n = this.children[e];
        n.visible && n.updateTransform();
      }
    }, t.prototype.calculateBounds = function() {
      this._bounds.clear(), this._calculateBounds();
      for (var e = 0; e < this.children.length; e++) {
        var r = this.children[e];
        if (!(!r.visible || !r.renderable))
          if (r.calculateBounds(), r._mask) {
            var n = r._mask.isMaskData ? r._mask.maskObject : r._mask;
            n ? (n.calculateBounds(), this._bounds.addBoundsMask(r._bounds, n._bounds)) : this._bounds.addBounds(r._bounds);
          } else r.filterArea ? this._bounds.addBoundsArea(r._bounds, r.filterArea) : this._bounds.addBounds(r._bounds);
      }
      this._bounds.updateID = this._boundsID;
    }, t.prototype.getLocalBounds = function(e, r) {
      r === void 0 && (r = !1);
      var n = i.prototype.getLocalBounds.call(this, e);
      if (!r)
        for (var s = 0, a = this.children.length; s < a; ++s) {
          var o = this.children[s];
          o.visible && o.updateTransform();
        }
      return n;
    }, t.prototype._calculateBounds = function() {
    }, t.prototype._renderWithCulling = function(e) {
      var r = e.renderTexture.sourceFrame;
      if (r.width > 0 && r.height > 0) {
        var n, s;
        if (this.cullArea ? (n = this.cullArea, s = this.worldTransform) : this._render !== t.prototype._render && (n = this.getBounds(!0)), n && r.intersects(n, s))
          this._render(e);
        else if (this.cullArea)
          return;
        for (var a = 0, o = this.children.length; a < o; ++a) {
          var h = this.children[a], l = h.cullable;
          h.cullable = l || !this.cullArea, h.render(e), h.cullable = l;
        }
      }
    }, t.prototype.render = function(e) {
      if (!(!this.visible || this.worldAlpha <= 0 || !this.renderable))
        if (this._mask || this.filters && this.filters.length)
          this.renderAdvanced(e);
        else if (this.cullable)
          this._renderWithCulling(e);
        else {
          this._render(e);
          for (var r = 0, n = this.children.length; r < n; ++r)
            this.children[r].render(e);
        }
    }, t.prototype.renderAdvanced = function(e) {
      var r = this.filters, n = this._mask;
      if (r) {
        this._enabledFilters || (this._enabledFilters = []), this._enabledFilters.length = 0;
        for (var s = 0; s < r.length; s++)
          r[s].enabled && this._enabledFilters.push(r[s]);
      }
      var a = r && this._enabledFilters && this._enabledFilters.length || n && (!n.isMaskData || n.enabled && (n.autoDetect || n.type !== Ft.NONE));
      if (a && e.batch.flush(), r && this._enabledFilters && this._enabledFilters.length && e.filter.push(this, this._enabledFilters), n && e.mask.push(this, this._mask), this.cullable)
        this._renderWithCulling(e);
      else {
        this._render(e);
        for (var s = 0, o = this.children.length; s < o; ++s)
          this.children[s].render(e);
      }
      a && e.batch.flush(), n && e.mask.pop(this), r && this._enabledFilters && this._enabledFilters.length && e.filter.pop();
    }, t.prototype._render = function(e) {
    }, t.prototype.destroy = function(e) {
      i.prototype.destroy.call(this), this.sortDirty = !1;
      var r = typeof e == "boolean" ? e : e && e.children, n = this.removeChildren(0, this.children.length);
      if (r)
        for (var s = 0; s < n.length; ++s)
          n[s].destroy(e);
    }, Object.defineProperty(t.prototype, "width", {
      /** The width of the Container, setting this will actually modify the scale to achieve the value set. */
      get: function() {
        return this.scale.x * this.getLocalBounds().width;
      },
      set: function(e) {
        var r = this.getLocalBounds().width;
        r !== 0 ? this.scale.x = e / r : this.scale.x = 1, this._width = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "height", {
      /** The height of the Container, setting this will actually modify the scale to achieve the value set. */
      get: function() {
        return this.scale.y * this.getLocalBounds().height;
      },
      set: function(e) {
        var r = this.getLocalBounds().height;
        r !== 0 ? this.scale.y = e / r : this.scale.y = 1, this._height = e;
      },
      enumerable: !1,
      configurable: !0
    }), t;
  })(Dt)
);
_e.prototype.containerUpdateTransform = _e.prototype.updateTransform;
/*!
 * @pixi/extensions - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/extensions is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var pi = function() {
  return pi = Object.assign || function(t) {
    for (var e = arguments, r, n = 1, s = arguments.length; n < s; n++) {
      r = e[n];
      for (var a in r)
        Object.prototype.hasOwnProperty.call(r, a) && (t[a] = r[a]);
    }
    return t;
  }, pi.apply(this, arguments);
}, _t;
(function(i) {
  i.Application = "application", i.RendererPlugin = "renderer-webgl-plugin", i.CanvasRendererPlugin = "renderer-canvas-plugin", i.Loader = "loader", i.LoadParser = "load-parser", i.ResolveParser = "resolve-parser", i.CacheParser = "cache-parser", i.DetectionParser = "detection-parser";
})(_t || (_t = {}));
var sl = function(i) {
  if (typeof i == "function" || typeof i == "object" && i.extension) {
    if (!i.extension)
      throw new Error("Extension class must have an extension object");
    var t = typeof i.extension != "object" ? { type: i.extension } : i.extension;
    i = pi(pi({}, t), { ref: i });
  }
  if (typeof i == "object")
    i = pi({}, i);
  else
    throw new Error("Invalid extension type");
  return typeof i.type == "string" && (i.type = [i.type]), i;
}, Ye = {
  /** @ignore */
  _addHandlers: null,
  /** @ignore */
  _removeHandlers: null,
  /** @ignore */
  _queue: {},
  /**
   * Remove extensions from PixiJS.
   * @param extensions - Extensions to be removed.
   * @returns {PIXI.extensions} For chaining.
   */
  remove: function() {
    for (var i = arguments, t = this, e = [], r = 0; r < arguments.length; r++)
      e[r] = i[r];
    return e.map(sl).forEach(function(n) {
      n.type.forEach(function(s) {
        var a, o;
        return (o = (a = t._removeHandlers)[s]) === null || o === void 0 ? void 0 : o.call(a, n);
      });
    }), this;
  },
  /**
   * Register new extensions with PixiJS.
   * @param extensions - The spread of extensions to add to PixiJS.
   * @returns {PIXI.extensions} For chaining.
   */
  add: function() {
    for (var i = arguments, t = this, e = [], r = 0; r < arguments.length; r++)
      e[r] = i[r];
    return e.map(sl).forEach(function(n) {
      n.type.forEach(function(s) {
        var a = t._addHandlers, o = t._queue;
        a[s] ? a[s](n) : (o[s] = o[s] || [], o[s].push(n));
      });
    }), this;
  },
  /**
   * Internal method to handle extensions by name.
   * @param type - The extension type.
   * @param onAdd  - Function for handling when extensions are added/registered passes {@link PIXI.ExtensionFormat}.
   * @param onRemove  - Function for handling when extensions are removed/unregistered passes {@link PIXI.ExtensionFormat}.
   * @returns {PIXI.extensions} For chaining.
   */
  handle: function(i, t, e) {
    var r = this._addHandlers = this._addHandlers || {}, n = this._removeHandlers = this._removeHandlers || {};
    if (r[i] || n[i])
      throw new Error("Extension type " + i + " already has a handler");
    r[i] = t, n[i] = e;
    var s = this._queue;
    return s[i] && (s[i].forEach(function(a) {
      return t(a);
    }), delete s[i]), this;
  },
  /**
   * Handle a type, but using a map by `name` property.
   * @param type - Type of extension to handle.
   * @param map - The object map of named extensions.
   * @returns {PIXI.extensions} For chaining.
   */
  handleByMap: function(i, t) {
    return this.handle(i, function(e) {
      t[e.name] = e.ref;
    }, function(e) {
      delete t[e.name];
    });
  },
  /**
   * Handle a type, but using a list of extensions.
   * @param type - Type of extension to handle.
   * @param list - The list of extensions.
   * @returns {PIXI.extensions} For chaining.
   */
  handleByList: function(i, t) {
    return this.handle(i, function(e) {
      var r, n;
      t.includes(e.ref) || (t.push(e.ref), i === _t.Loader && ((n = (r = e.ref).add) === null || n === void 0 || n.call(r)));
    }, function(e) {
      var r = t.indexOf(e.ref);
      r !== -1 && t.splice(r, 1);
    });
  }
};
/*!
 * @pixi/runner - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/runner is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
var Vt = (
  /** @class */
  (function() {
    function i(t) {
      this.items = [], this._name = t, this._aliasCount = 0;
    }
    return i.prototype.emit = function(t, e, r, n, s, a, o, h) {
      if (arguments.length > 8)
        throw new Error("max arguments reached");
      var l = this, u = l.name, c = l.items;
      this._aliasCount++;
      for (var f = 0, p = c.length; f < p; f++)
        c[f][u](t, e, r, n, s, a, o, h);
      return c === this.items && this._aliasCount--, this;
    }, i.prototype.ensureNonAliasedItems = function() {
      this._aliasCount > 0 && this.items.length > 1 && (this._aliasCount = 0, this.items = this.items.slice(0));
    }, i.prototype.add = function(t) {
      return t[this._name] && (this.ensureNonAliasedItems(), this.remove(t), this.items.push(t)), this;
    }, i.prototype.remove = function(t) {
      var e = this.items.indexOf(t);
      return e !== -1 && (this.ensureNonAliasedItems(), this.items.splice(e, 1)), this;
    }, i.prototype.contains = function(t) {
      return this.items.indexOf(t) !== -1;
    }, i.prototype.removeAll = function() {
      return this.ensureNonAliasedItems(), this.items.length = 0, this;
    }, i.prototype.destroy = function() {
      this.removeAll(), this.items = null, this._name = null;
    }, Object.defineProperty(i.prototype, "empty", {
      /**
       * `true` if there are no this Runner contains no listeners
       * @readonly
       */
      get: function() {
        return this.items.length === 0;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "name", {
      /**
       * The name of the runner.
       * @readonly
       */
      get: function() {
        return this._name;
      },
      enumerable: !1,
      configurable: !0
    }), i;
  })()
);
Object.defineProperties(Vt.prototype, {
  /**
   * Alias for `emit`
   * @memberof PIXI.Runner#
   * @method dispatch
   * @see PIXI.Runner#emit
   */
  dispatch: { value: Vt.prototype.emit },
  /**
   * Alias for `emit`
   * @memberof PIXI.Runner#
   * @method run
   * @see PIXI.Runner#emit
   */
  run: { value: Vt.prototype.emit }
});
/*!
 * @pixi/ticker - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/ticker is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
it.TARGET_FPMS = 0.06;
var ze;
(function(i) {
  i[i.INTERACTION = 50] = "INTERACTION", i[i.HIGH = 25] = "HIGH", i[i.NORMAL = 0] = "NORMAL", i[i.LOW = -25] = "LOW", i[i.UTILITY = -50] = "UTILITY";
})(ze || (ze = {}));
var Ys = (
  /** @class */
  (function() {
    function i(t, e, r, n) {
      e === void 0 && (e = null), r === void 0 && (r = 0), n === void 0 && (n = !1), this.next = null, this.previous = null, this._destroyed = !1, this.fn = t, this.context = e, this.priority = r, this.once = n;
    }
    return i.prototype.match = function(t, e) {
      return e === void 0 && (e = null), this.fn === t && this.context === e;
    }, i.prototype.emit = function(t) {
      this.fn && (this.context ? this.fn.call(this.context, t) : this.fn(t));
      var e = this.next;
      return this.once && this.destroy(!0), this._destroyed && (this.next = null), e;
    }, i.prototype.connect = function(t) {
      this.previous = t, t.next && (t.next.previous = this), this.next = t.next, t.next = this;
    }, i.prototype.destroy = function(t) {
      t === void 0 && (t = !1), this._destroyed = !0, this.fn = null, this.context = null, this.previous && (this.previous.next = this.next), this.next && (this.next.previous = this.previous);
      var e = this.next;
      return this.next = t ? null : e, this.previous = null, e;
    }, i;
  })()
), Ut = (
  /** @class */
  (function() {
    function i() {
      var t = this;
      this.autoStart = !1, this.deltaTime = 1, this.lastTime = -1, this.speed = 1, this.started = !1, this._requestId = null, this._maxElapsedMS = 100, this._minElapsedMS = 0, this._protected = !1, this._lastFrame = -1, this._head = new Ys(null, null, 1 / 0), this.deltaMS = 1 / it.TARGET_FPMS, this.elapsedMS = 1 / it.TARGET_FPMS, this._tick = function(e) {
        t._requestId = null, t.started && (t.update(e), t.started && t._requestId === null && t._head.next && (t._requestId = requestAnimationFrame(t._tick)));
      };
    }
    return i.prototype._requestIfNeeded = function() {
      this._requestId === null && this._head.next && (this.lastTime = performance.now(), this._lastFrame = this.lastTime, this._requestId = requestAnimationFrame(this._tick));
    }, i.prototype._cancelIfNeeded = function() {
      this._requestId !== null && (cancelAnimationFrame(this._requestId), this._requestId = null);
    }, i.prototype._startIfPossible = function() {
      this.started ? this._requestIfNeeded() : this.autoStart && this.start();
    }, i.prototype.add = function(t, e, r) {
      return r === void 0 && (r = ze.NORMAL), this._addListener(new Ys(t, e, r));
    }, i.prototype.addOnce = function(t, e, r) {
      return r === void 0 && (r = ze.NORMAL), this._addListener(new Ys(t, e, r, !0));
    }, i.prototype._addListener = function(t) {
      var e = this._head.next, r = this._head;
      if (!e)
        t.connect(r);
      else {
        for (; e; ) {
          if (t.priority > e.priority) {
            t.connect(r);
            break;
          }
          r = e, e = e.next;
        }
        t.previous || t.connect(r);
      }
      return this._startIfPossible(), this;
    }, i.prototype.remove = function(t, e) {
      for (var r = this._head.next; r; )
        r.match(t, e) ? r = r.destroy() : r = r.next;
      return this._head.next || this._cancelIfNeeded(), this;
    }, Object.defineProperty(i.prototype, "count", {
      /**
       * The number of listeners on this ticker, calculated by walking through linked list
       * @readonly
       * @member {number}
       */
      get: function() {
        if (!this._head)
          return 0;
        for (var t = 0, e = this._head; e = e.next; )
          t++;
        return t;
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.start = function() {
      this.started || (this.started = !0, this._requestIfNeeded());
    }, i.prototype.stop = function() {
      this.started && (this.started = !1, this._cancelIfNeeded());
    }, i.prototype.destroy = function() {
      if (!this._protected) {
        this.stop();
        for (var t = this._head.next; t; )
          t = t.destroy(!0);
        this._head.destroy(), this._head = null;
      }
    }, i.prototype.update = function(t) {
      t === void 0 && (t = performance.now());
      var e;
      if (t > this.lastTime) {
        if (e = this.elapsedMS = t - this.lastTime, e > this._maxElapsedMS && (e = this._maxElapsedMS), e *= this.speed, this._minElapsedMS) {
          var r = t - this._lastFrame | 0;
          if (r < this._minElapsedMS)
            return;
          this._lastFrame = t - r % this._minElapsedMS;
        }
        this.deltaMS = e, this.deltaTime = this.deltaMS * it.TARGET_FPMS;
        for (var n = this._head, s = n.next; s; )
          s = s.emit(this.deltaTime);
        n.next || this._cancelIfNeeded();
      } else
        this.deltaTime = this.deltaMS = this.elapsedMS = 0;
      this.lastTime = t;
    }, Object.defineProperty(i.prototype, "FPS", {
      /**
       * The frames per second at which this ticker is running.
       * The default is approximately 60 in most modern browsers.
       * **Note:** This does not factor in the value of
       * {@link PIXI.Ticker#speed}, which is specific
       * to scaling {@link PIXI.Ticker#deltaTime}.
       * @member {number}
       * @readonly
       */
      get: function() {
        return 1e3 / this.elapsedMS;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "minFPS", {
      /**
       * Manages the maximum amount of milliseconds allowed to
       * elapse between invoking {@link PIXI.Ticker#update}.
       * This value is used to cap {@link PIXI.Ticker#deltaTime},
       * but does not effect the measured value of {@link PIXI.Ticker#FPS}.
       * When setting this property it is clamped to a value between
       * `0` and `PIXI.settings.TARGET_FPMS * 1000`.
       * @member {number}
       * @default 10
       */
      get: function() {
        return 1e3 / this._maxElapsedMS;
      },
      set: function(t) {
        var e = Math.min(this.maxFPS, t), r = Math.min(Math.max(0, e) / 1e3, it.TARGET_FPMS);
        this._maxElapsedMS = 1 / r;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "maxFPS", {
      /**
       * Manages the minimum amount of milliseconds required to
       * elapse between invoking {@link PIXI.Ticker#update}.
       * This will effect the measured value of {@link PIXI.Ticker#FPS}.
       * If it is set to `0`, then there is no limit; PixiJS will render as many frames as it can.
       * Otherwise it will be at least `minFPS`
       * @member {number}
       * @default 0
       */
      get: function() {
        return this._minElapsedMS ? Math.round(1e3 / this._minElapsedMS) : 0;
      },
      set: function(t) {
        if (t === 0)
          this._minElapsedMS = 0;
        else {
          var e = Math.max(this.minFPS, t);
          this._minElapsedMS = 1 / (e / 1e3);
        }
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i, "shared", {
      /**
       * The shared ticker instance used by {@link PIXI.AnimatedSprite} and by
       * {@link PIXI.VideoResource} to update animation frames / video textures.
       *
       * It may also be used by {@link PIXI.Application} if created with the `sharedTicker` option property set to true.
       *
       * The property {@link PIXI.Ticker#autoStart} is set to `true` for this instance.
       * Please follow the examples for usage, including how to opt-out of auto-starting the shared ticker.
       * @example
       * let ticker = PIXI.Ticker.shared;
       * // Set this to prevent starting this ticker when listeners are added.
       * // By default this is true only for the PIXI.Ticker.shared instance.
       * ticker.autoStart = false;
       * // FYI, call this to ensure the ticker is stopped. It should be stopped
       * // if you have not attempted to render anything yet.
       * ticker.stop();
       * // Call this when you are ready for a running shared ticker.
       * ticker.start();
       * @example
       * // You may use the shared ticker to render...
       * let renderer = PIXI.autoDetectRenderer();
       * let stage = new PIXI.Container();
       * document.body.appendChild(renderer.view);
       * ticker.add(function (time) {
       *     renderer.render(stage);
       * });
       * @example
       * // Or you can just update it manually.
       * ticker.autoStart = false;
       * ticker.stop();
       * function animate(time) {
       *     ticker.update(time);
       *     renderer.render(stage);
       *     requestAnimationFrame(animate);
       * }
       * animate(performance.now());
       * @member {PIXI.Ticker}
       * @static
       */
      get: function() {
        if (!i._shared) {
          var t = i._shared = new i();
          t.autoStart = !0, t._protected = !0;
        }
        return i._shared;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i, "system", {
      /**
       * The system ticker instance used by {@link PIXI.InteractionManager} and by
       * {@link PIXI.BasePrepare} for core timing functionality that shouldn't usually need to be paused,
       * unlike the `shared` ticker which drives visual animations and rendering which may want to be paused.
       *
       * The property {@link PIXI.Ticker#autoStart} is set to `true` for this instance.
       * @member {PIXI.Ticker}
       * @static
       */
      get: function() {
        if (!i._system) {
          var t = i._system = new i();
          t.autoStart = !0, t._protected = !0;
        }
        return i._system;
      },
      enumerable: !1,
      configurable: !0
    }), i;
  })()
), cm = (
  /** @class */
  (function() {
    function i() {
    }
    return i.init = function(t) {
      var e = this;
      t = Object.assign({
        autoStart: !0,
        sharedTicker: !1
      }, t), Object.defineProperty(this, "ticker", {
        set: function(r) {
          this._ticker && this._ticker.remove(this.render, this), this._ticker = r, r && r.add(this.render, this, ze.LOW);
        },
        get: function() {
          return this._ticker;
        }
      }), this.stop = function() {
        e._ticker.stop();
      }, this.start = function() {
        e._ticker.start();
      }, this._ticker = null, this.ticker = t.sharedTicker ? Ut.shared : new Ut(), t.autoStart && this.start();
    }, i.destroy = function() {
      if (this._ticker) {
        var t = this._ticker;
        this.ticker = null, t.destroy();
      }
    }, i.extension = _t.Application, i;
  })()
);
/*!
 * @pixi/core - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/core is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
it.PREFER_ENV = Ae.any ? je.WEBGL : je.WEBGL2;
it.STRICT_TEXTURE_CACHE = !1;
var wa = [];
function Du(i, t) {
  if (!i)
    return null;
  var e = "";
  if (typeof i == "string") {
    var r = /\.(\w{3,4})(?:$|\?|#)/i.exec(i);
    r && (e = r[1].toLowerCase());
  }
  for (var n = wa.length - 1; n >= 0; --n) {
    var s = wa[n];
    if (s.test && s.test(i, e))
      return new s(i, t);
  }
  throw new Error("Unrecognized source type to auto-detect Resource");
}
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Pa = function(i, t) {
  return Pa = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Pa(i, t);
};
function Tt(i, t) {
  Pa(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var Ma = function() {
  return Ma = Object.assign || function(t) {
    for (var e = arguments, r, n = 1, s = arguments.length; n < s; n++) {
      r = e[n];
      for (var a in r)
        Object.prototype.hasOwnProperty.call(r, a) && (t[a] = r[a]);
    }
    return t;
  }, Ma.apply(this, arguments);
};
function fm(i, t) {
  var e = {};
  for (var r in i)
    Object.prototype.hasOwnProperty.call(i, r) && t.indexOf(r) < 0 && (e[r] = i[r]);
  if (i != null && typeof Object.getOwnPropertySymbols == "function")
    for (var n = 0, r = Object.getOwnPropertySymbols(i); n < r.length; n++)
      t.indexOf(r[n]) < 0 && Object.prototype.propertyIsEnumerable.call(i, r[n]) && (e[r[n]] = i[r[n]]);
  return e;
}
var gi = (
  /** @class */
  (function() {
    function i(t, e) {
      t === void 0 && (t = 0), e === void 0 && (e = 0), this._width = t, this._height = e, this.destroyed = !1, this.internal = !1, this.onResize = new Vt("setRealSize"), this.onUpdate = new Vt("update"), this.onError = new Vt("onError");
    }
    return i.prototype.bind = function(t) {
      this.onResize.add(t), this.onUpdate.add(t), this.onError.add(t), (this._width || this._height) && this.onResize.emit(this._width, this._height);
    }, i.prototype.unbind = function(t) {
      this.onResize.remove(t), this.onUpdate.remove(t), this.onError.remove(t);
    }, i.prototype.resize = function(t, e) {
      (t !== this._width || e !== this._height) && (this._width = t, this._height = e, this.onResize.emit(t, e));
    }, Object.defineProperty(i.prototype, "valid", {
      /**
       * Has been validated
       * @readonly
       */
      get: function() {
        return !!this._width && !!this._height;
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.update = function() {
      this.destroyed || this.onUpdate.emit();
    }, i.prototype.load = function() {
      return Promise.resolve(this);
    }, Object.defineProperty(i.prototype, "width", {
      /**
       * The width of the resource.
       * @readonly
       */
      get: function() {
        return this._width;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "height", {
      /**
       * The height of the resource.
       * @readonly
       */
      get: function() {
        return this._height;
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.style = function(t, e, r) {
      return !1;
    }, i.prototype.dispose = function() {
    }, i.prototype.destroy = function() {
      this.destroyed || (this.destroyed = !0, this.dispose(), this.onError.removeAll(), this.onError = null, this.onResize.removeAll(), this.onResize = null, this.onUpdate.removeAll(), this.onUpdate = null);
    }, i.test = function(t, e) {
      return !1;
    }, i;
  })()
), Si = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e, r) {
      var n = this, s = r || {}, a = s.width, o = s.height;
      if (!a || !o)
        throw new Error("BufferResource width or height invalid");
      return n = i.call(this, a, o) || this, n.data = e, n;
    }
    return t.prototype.upload = function(e, r, n) {
      var s = e.gl;
      s.pixelStorei(s.UNPACK_PREMULTIPLY_ALPHA_WEBGL, r.alphaMode === ge.UNPACK);
      var a = r.realWidth, o = r.realHeight;
      return n.width === a && n.height === o ? s.texSubImage2D(r.target, 0, 0, 0, a, o, r.format, n.type, this.data) : (n.width = a, n.height = o, s.texImage2D(r.target, 0, n.internalFormat, a, o, 0, r.format, n.type, this.data)), !0;
    }, t.prototype.dispose = function() {
      this.data = null;
    }, t.test = function(e) {
      return e instanceof Float32Array || e instanceof Uint8Array || e instanceof Uint32Array;
    }, t;
  })(gi)
), dm = {
  scaleMode: ae.NEAREST,
  format: K.RGBA,
  alphaMode: ge.NPM
}, pt = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e, r) {
      e === void 0 && (e = null), r === void 0 && (r = null);
      var n = i.call(this) || this;
      r = r || {};
      var s = r.alphaMode, a = r.mipmap, o = r.anisotropicLevel, h = r.scaleMode, l = r.width, u = r.height, c = r.wrapMode, f = r.format, p = r.type, v = r.target, m = r.resolution, d = r.resourceOptions;
      return e && !(e instanceof gi) && (e = Du(e, d), e.internal = !0), n.resolution = m || it.RESOLUTION, n.width = Math.round((l || 0) * n.resolution) / n.resolution, n.height = Math.round((u || 0) * n.resolution) / n.resolution, n._mipmap = a !== void 0 ? a : it.MIPMAP_TEXTURES, n.anisotropicLevel = o !== void 0 ? o : it.ANISOTROPIC_LEVEL, n._wrapMode = c || it.WRAP_MODE, n._scaleMode = h !== void 0 ? h : it.SCALE_MODE, n.format = f || K.RGBA, n.type = p || ot.UNSIGNED_BYTE, n.target = v || Er.TEXTURE_2D, n.alphaMode = s !== void 0 ? s : ge.UNPACK, n.uid = wr(), n.touched = 0, n.isPowerOfTwo = !1, n._refreshPOT(), n._glTextures = {}, n.dirtyId = 0, n.dirtyStyleId = 0, n.cacheId = null, n.valid = l > 0 && u > 0, n.textureCacheIds = [], n.destroyed = !1, n.resource = null, n._batchEnabled = 0, n._batchLocation = 0, n.parentTextureArray = null, n.setResource(e), n;
    }
    return Object.defineProperty(t.prototype, "realWidth", {
      /**
       * Pixel width of the source of this texture
       * @readonly
       */
      get: function() {
        return Math.round(this.width * this.resolution);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "realHeight", {
      /**
       * Pixel height of the source of this texture
       * @readonly
       */
      get: function() {
        return Math.round(this.height * this.resolution);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "mipmap", {
      /**
       * Mipmap mode of the texture, affects downscaled images
       * @default PIXI.settings.MIPMAP_TEXTURES
       */
      get: function() {
        return this._mipmap;
      },
      set: function(e) {
        this._mipmap !== e && (this._mipmap = e, this.dirtyStyleId++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "scaleMode", {
      /**
       * The scale mode to apply when scaling this texture
       * @default PIXI.settings.SCALE_MODE
       */
      get: function() {
        return this._scaleMode;
      },
      set: function(e) {
        this._scaleMode !== e && (this._scaleMode = e, this.dirtyStyleId++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "wrapMode", {
      /**
       * How the texture wraps
       * @default PIXI.settings.WRAP_MODE
       */
      get: function() {
        return this._wrapMode;
      },
      set: function(e) {
        this._wrapMode !== e && (this._wrapMode = e, this.dirtyStyleId++);
      },
      enumerable: !1,
      configurable: !0
    }), t.prototype.setStyle = function(e, r) {
      var n;
      return e !== void 0 && e !== this.scaleMode && (this.scaleMode = e, n = !0), r !== void 0 && r !== this.mipmap && (this.mipmap = r, n = !0), n && this.dirtyStyleId++, this;
    }, t.prototype.setSize = function(e, r, n) {
      return n = n || this.resolution, this.setRealSize(e * n, r * n, n);
    }, t.prototype.setRealSize = function(e, r, n) {
      return this.resolution = n || this.resolution, this.width = Math.round(e) / this.resolution, this.height = Math.round(r) / this.resolution, this._refreshPOT(), this.update(), this;
    }, t.prototype._refreshPOT = function() {
      this.isPowerOfTwo = tl(this.realWidth) && tl(this.realHeight);
    }, t.prototype.setResolution = function(e) {
      var r = this.resolution;
      return r === e ? this : (this.resolution = e, this.valid && (this.width = Math.round(this.width * r) / e, this.height = Math.round(this.height * r) / e, this.emit("update", this)), this._refreshPOT(), this);
    }, t.prototype.setResource = function(e) {
      if (this.resource === e)
        return this;
      if (this.resource)
        throw new Error("Resource can be set only once");
      return e.bind(this), this.resource = e, this;
    }, t.prototype.update = function() {
      this.valid ? (this.dirtyId++, this.dirtyStyleId++, this.emit("update", this)) : this.width > 0 && this.height > 0 && (this.valid = !0, this.emit("loaded", this), this.emit("update", this));
    }, t.prototype.onError = function(e) {
      this.emit("error", this, e);
    }, t.prototype.destroy = function() {
      this.resource && (this.resource.unbind(this), this.resource.internal && this.resource.destroy(), this.resource = null), this.cacheId && (delete ar[this.cacheId], delete Ge[this.cacheId], this.cacheId = null), this.dispose(), t.removeFromCache(this), this.textureCacheIds = null, this.destroyed = !0;
    }, t.prototype.dispose = function() {
      this.emit("dispose", this);
    }, t.prototype.castToBaseTexture = function() {
      return this;
    }, t.from = function(e, r, n) {
      n === void 0 && (n = it.STRICT_TEXTURE_CACHE);
      var s = typeof e == "string", a = null;
      if (s)
        a = e;
      else {
        if (!e._pixiId) {
          var o = r && r.pixiIdPrefix || "pixiid";
          e._pixiId = o + "_" + wr();
        }
        a = e._pixiId;
      }
      var h = ar[a];
      if (s && n && !h)
        throw new Error('The cacheId "' + a + '" does not exist in BaseTextureCache.');
      return h || (h = new t(e, r), h.cacheId = a, t.addToCache(h, a)), h;
    }, t.fromBuffer = function(e, r, n, s) {
      e = e || new Float32Array(r * n * 4);
      var a = new Si(e, { width: r, height: n }), o = e instanceof Float32Array ? ot.FLOAT : ot.UNSIGNED_BYTE;
      return new t(a, Object.assign({}, dm, s || { width: r, height: n, type: o }));
    }, t.addToCache = function(e, r) {
      r && (e.textureCacheIds.indexOf(r) === -1 && e.textureCacheIds.push(r), ar[r] && console.warn("BaseTexture added to the cache with an id [" + r + "] that already had an entry"), ar[r] = e);
    }, t.removeFromCache = function(e) {
      if (typeof e == "string") {
        var r = ar[e];
        if (r) {
          var n = r.textureCacheIds.indexOf(e);
          return n > -1 && r.textureCacheIds.splice(n, 1), delete ar[e], r;
        }
      } else if (e && e.textureCacheIds) {
        for (var s = 0; s < e.textureCacheIds.length; ++s)
          delete ar[e.textureCacheIds[s]];
        return e.textureCacheIds.length = 0, e;
      }
      return null;
    }, t._globalBatch = 0, t;
  })(ir)
), Fu = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e, r) {
      var n = this, s = r || {}, a = s.width, o = s.height;
      n = i.call(this, a, o) || this, n.items = [], n.itemDirtyIds = [];
      for (var h = 0; h < e; h++) {
        var l = new pt();
        n.items.push(l), n.itemDirtyIds.push(-2);
      }
      return n.length = e, n._load = null, n.baseTexture = null, n;
    }
    return t.prototype.initFromArray = function(e, r) {
      for (var n = 0; n < this.length; n++)
        e[n] && (e[n].castToBaseTexture ? this.addBaseTextureAt(e[n].castToBaseTexture(), n) : e[n] instanceof gi ? this.addResourceAt(e[n], n) : this.addResourceAt(Du(e[n], r), n));
    }, t.prototype.dispose = function() {
      for (var e = 0, r = this.length; e < r; e++)
        this.items[e].destroy();
      this.items = null, this.itemDirtyIds = null, this._load = null;
    }, t.prototype.addResourceAt = function(e, r) {
      if (!this.items[r])
        throw new Error("Index " + r + " is out of bounds");
      return e.valid && !this.valid && this.resize(e.width, e.height), this.items[r].setResource(e), this;
    }, t.prototype.bind = function(e) {
      if (this.baseTexture !== null)
        throw new Error("Only one base texture per TextureArray is allowed");
      i.prototype.bind.call(this, e);
      for (var r = 0; r < this.length; r++)
        this.items[r].parentTextureArray = e, this.items[r].on("update", e.update, e);
    }, t.prototype.unbind = function(e) {
      i.prototype.unbind.call(this, e);
      for (var r = 0; r < this.length; r++)
        this.items[r].parentTextureArray = null, this.items[r].off("update", e.update, e);
    }, t.prototype.load = function() {
      var e = this;
      if (this._load)
        return this._load;
      var r = this.items.map(function(s) {
        return s.resource;
      }).filter(function(s) {
        return s;
      }), n = r.map(function(s) {
        return s.load();
      });
      return this._load = Promise.all(n).then(function() {
        var s = e.items[0], a = s.realWidth, o = s.realHeight;
        return e.resize(a, o), Promise.resolve(e);
      }), this._load;
    }, t;
  })(gi)
), pm = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e, r) {
      var n = this, s = r || {}, a = s.width, o = s.height, h, l;
      return Array.isArray(e) ? (h = e, l = e.length) : l = e, n = i.call(this, l, { width: a, height: o }) || this, h && n.initFromArray(h, r), n;
    }
    return t.prototype.addBaseTextureAt = function(e, r) {
      if (e.resource)
        this.addResourceAt(e.resource, r);
      else
        throw new Error("ArrayResource does not support RenderTexture");
      return this;
    }, t.prototype.bind = function(e) {
      i.prototype.bind.call(this, e), e.target = Er.TEXTURE_2D_ARRAY;
    }, t.prototype.upload = function(e, r, n) {
      var s = this, a = s.length, o = s.itemDirtyIds, h = s.items, l = e.gl;
      n.dirtyId < 0 && l.texImage3D(l.TEXTURE_2D_ARRAY, 0, n.internalFormat, this._width, this._height, a, 0, r.format, n.type, null);
      for (var u = 0; u < a; u++) {
        var c = h[u];
        o[u] < c.dirtyId && (o[u] = c.dirtyId, c.valid && l.texSubImage3D(
          l.TEXTURE_2D_ARRAY,
          0,
          0,
          // xoffset
          0,
          // yoffset
          u,
          // zoffset
          c.resource.width,
          c.resource.height,
          1,
          r.format,
          n.type,
          c.resource.source
        ));
      }
      return !0;
    }, t;
  })(Fu)
), er = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e) {
      var r = this, n = e, s = n.naturalWidth || n.videoWidth || n.width, a = n.naturalHeight || n.videoHeight || n.height;
      return r = i.call(this, s, a) || this, r.source = e, r.noSubImage = !1, r;
    }
    return t.crossOrigin = function(e, r, n) {
      n === void 0 && r.indexOf("data:") !== 0 ? e.crossOrigin = im(r) : n !== !1 && (e.crossOrigin = typeof n == "string" ? n : "anonymous");
    }, t.prototype.upload = function(e, r, n, s) {
      var a = e.gl, o = r.realWidth, h = r.realHeight;
      if (s = s || this.source, s instanceof HTMLImageElement) {
        if (!s.complete || s.naturalWidth === 0)
          return !1;
      } else if (s instanceof HTMLVideoElement && s.readyState <= 1)
        return !1;
      return a.pixelStorei(a.UNPACK_PREMULTIPLY_ALPHA_WEBGL, r.alphaMode === ge.UNPACK), !this.noSubImage && r.target === a.TEXTURE_2D && n.width === o && n.height === h ? a.texSubImage2D(a.TEXTURE_2D, 0, 0, 0, r.format, n.type, s) : (n.width = o, n.height = h, a.texImage2D(r.target, 0, n.internalFormat, r.format, n.type, s)), !0;
    }, t.prototype.update = function() {
      if (!this.destroyed) {
        var e = this.source, r = e.naturalWidth || e.videoWidth || e.width, n = e.naturalHeight || e.videoHeight || e.height;
        this.resize(r, n), i.prototype.update.call(this);
      }
    }, t.prototype.dispose = function() {
      this.source = null;
    }, t;
  })(gi)
), vm = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e) {
      return i.call(this, e) || this;
    }
    return t.test = function(e) {
      var r = globalThis.OffscreenCanvas;
      return r && e instanceof r ? !0 : globalThis.HTMLCanvasElement && e instanceof HTMLCanvasElement;
    }, t;
  })(er)
), mm = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e, r) {
      var n = this, s = r || {}, a = s.width, o = s.height, h = s.autoLoad, l = s.linkBaseTexture;
      if (e && e.length !== t.SIDES)
        throw new Error("Invalid length. Got " + e.length + ", expected 6");
      n = i.call(this, 6, { width: a, height: o }) || this;
      for (var u = 0; u < t.SIDES; u++)
        n.items[u].target = Er.TEXTURE_CUBE_MAP_POSITIVE_X + u;
      return n.linkBaseTexture = l !== !1, e && n.initFromArray(e, r), h !== !1 && n.load(), n;
    }
    return t.prototype.bind = function(e) {
      i.prototype.bind.call(this, e), e.target = Er.TEXTURE_CUBE_MAP;
    }, t.prototype.addBaseTextureAt = function(e, r, n) {
      if (!this.items[r])
        throw new Error("Index " + r + " is out of bounds");
      if (!this.linkBaseTexture || e.parentTextureArray || Object.keys(e._glTextures).length > 0)
        if (e.resource)
          this.addResourceAt(e.resource, r);
        else
          throw new Error("CubeResource does not support copying of renderTexture.");
      else
        e.target = Er.TEXTURE_CUBE_MAP_POSITIVE_X + r, e.parentTextureArray = this.baseTexture, this.items[r] = e;
      return e.valid && !this.valid && this.resize(e.realWidth, e.realHeight), this.items[r] = e, this;
    }, t.prototype.upload = function(e, r, n) {
      for (var s = this.itemDirtyIds, a = 0; a < t.SIDES; a++) {
        var o = this.items[a];
        (s[a] < o.dirtyId || n.dirtyId < r.dirtyId) && (o.valid && o.resource ? (o.resource.upload(e, o, n), s[a] = o.dirtyId) : s[a] < -1 && (e.gl.texImage2D(o.target, 0, n.internalFormat, r.realWidth, r.realHeight, 0, r.format, n.type, null), s[a] = -1));
      }
      return !0;
    }, t.test = function(e) {
      return Array.isArray(e) && e.length === t.SIDES;
    }, t.SIDES = 6, t;
  })(Fu)
), Lu = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e, r) {
      var n = this;
      if (r = r || {}, !(e instanceof HTMLImageElement)) {
        var s = new Image();
        er.crossOrigin(s, e, r.crossorigin), s.src = e, e = s;
      }
      return n = i.call(this, e) || this, !e.complete && n._width && n._height && (n._width = 0, n._height = 0), n.url = e.src, n._process = null, n.preserveBitmap = !1, n.createBitmap = (r.createBitmap !== void 0 ? r.createBitmap : it.CREATE_IMAGE_BITMAP) && !!globalThis.createImageBitmap, n.alphaMode = typeof r.alphaMode == "number" ? r.alphaMode : null, n.bitmap = null, n._load = null, r.autoLoad !== !1 && n.load(), n;
    }
    return t.prototype.load = function(e) {
      var r = this;
      return this._load ? this._load : (e !== void 0 && (this.createBitmap = e), this._load = new Promise(function(n, s) {
        var a = r.source;
        r.url = a.src;
        var o = function() {
          r.destroyed || (a.onload = null, a.onerror = null, r.resize(a.width, a.height), r._load = null, r.createBitmap ? n(r.process()) : n(r));
        };
        a.complete && a.src ? o() : (a.onload = o, a.onerror = function(h) {
          s(h), r.onError.emit(h);
        });
      }), this._load);
    }, t.prototype.process = function() {
      var e = this, r = this.source;
      if (this._process !== null)
        return this._process;
      if (this.bitmap !== null || !globalThis.createImageBitmap)
        return Promise.resolve(this);
      var n = globalThis.createImageBitmap, s = !r.crossOrigin || r.crossOrigin === "anonymous";
      return this._process = fetch(r.src, {
        mode: s ? "cors" : "no-cors"
      }).then(function(a) {
        return a.blob();
      }).then(function(a) {
        return n(a, 0, 0, r.width, r.height, {
          premultiplyAlpha: e.alphaMode === null || e.alphaMode === ge.UNPACK ? "premultiply" : "none"
        });
      }).then(function(a) {
        return e.destroyed ? Promise.reject() : (e.bitmap = a, e.update(), e._process = null, Promise.resolve(e));
      }), this._process;
    }, t.prototype.upload = function(e, r, n) {
      if (typeof this.alphaMode == "number" && (r.alphaMode = this.alphaMode), !this.createBitmap)
        return i.prototype.upload.call(this, e, r, n);
      if (!this.bitmap && (this.process(), !this.bitmap))
        return !1;
      if (i.prototype.upload.call(this, e, r, n, this.bitmap), !this.preserveBitmap) {
        var s = !0, a = r._glTextures;
        for (var o in a) {
          var h = a[o];
          if (h !== n && h.dirtyId !== r.dirtyId) {
            s = !1;
            break;
          }
        }
        s && (this.bitmap.close && this.bitmap.close(), this.bitmap = null);
      }
      return !0;
    }, t.prototype.dispose = function() {
      this.source.onload = null, this.source.onerror = null, i.prototype.dispose.call(this), this.bitmap && (this.bitmap.close(), this.bitmap = null), this._process = null, this._load = null;
    }, t.test = function(e) {
      return typeof e == "string" || e instanceof HTMLImageElement;
    }, t;
  })(er)
), gm = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e, r) {
      var n = this;
      return r = r || {}, n = i.call(this, it.ADAPTER.createCanvas()) || this, n._width = 0, n._height = 0, n.svg = e, n.scale = r.scale || 1, n._overrideWidth = r.width, n._overrideHeight = r.height, n._resolve = null, n._crossorigin = r.crossorigin, n._load = null, r.autoLoad !== !1 && n.load(), n;
    }
    return t.prototype.load = function() {
      var e = this;
      return this._load ? this._load : (this._load = new Promise(function(r) {
        if (e._resolve = function() {
          e.resize(e.source.width, e.source.height), r(e);
        }, t.SVG_XML.test(e.svg.trim())) {
          if (!btoa)
            throw new Error("Your browser doesn't support base64 conversions.");
          e.svg = "data:image/svg+xml;base64," + btoa(unescape(encodeURIComponent(e.svg)));
        }
        e._loadSvg();
      }), this._load);
    }, t.prototype._loadSvg = function() {
      var e = this, r = new Image();
      er.crossOrigin(r, this.svg, this._crossorigin), r.src = this.svg, r.onerror = function(n) {
        e._resolve && (r.onerror = null, e.onError.emit(n));
      }, r.onload = function() {
        if (e._resolve) {
          var n = r.width, s = r.height;
          if (!n || !s)
            throw new Error("The SVG image must have width and height defined (in pixels), canvas API needs them.");
          var a = n * e.scale, o = s * e.scale;
          (e._overrideWidth || e._overrideHeight) && (a = e._overrideWidth || e._overrideHeight / s * n, o = e._overrideHeight || e._overrideWidth / n * s), a = Math.round(a), o = Math.round(o);
          var h = e.source;
          h.width = a, h.height = o, h._pixiId = "canvas_" + wr(), h.getContext("2d").drawImage(r, 0, 0, n, s, 0, 0, a, o), e._resolve(), e._resolve = null;
        }
      };
    }, t.getSize = function(e) {
      var r = t.SVG_SIZE.exec(e), n = {};
      return r && (n[r[1]] = Math.round(parseFloat(r[3])), n[r[5]] = Math.round(parseFloat(r[7]))), n;
    }, t.prototype.dispose = function() {
      i.prototype.dispose.call(this), this._resolve = null, this._crossorigin = null;
    }, t.test = function(e, r) {
      return r === "svg" || typeof e == "string" && e.startsWith("data:image/svg+xml") || typeof e == "string" && t.SVG_XML.test(e);
    }, t.SVG_XML = /^(<\?xml[^?]+\?>)?\s*(<!--[^(-->)]*-->)?\s*\<svg/m, t.SVG_SIZE = /<svg[^>]*(?:\s(width|height)=('|")(\d*(?:\.\d+)?)(?:px)?('|"))[^>]*(?:\s(width|height)=('|")(\d*(?:\.\d+)?)(?:px)?('|"))[^>]*>/i, t;
  })(er)
), _m = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e, r) {
      var n = this;
      if (r = r || {}, !(e instanceof HTMLVideoElement)) {
        var s = document.createElement("video");
        s.setAttribute("preload", "auto"), s.setAttribute("webkit-playsinline", ""), s.setAttribute("playsinline", ""), typeof e == "string" && (e = [e]);
        var a = e[0].src || e[0];
        er.crossOrigin(s, a, r.crossorigin);
        for (var o = 0; o < e.length; ++o) {
          var h = document.createElement("source"), l = e[o], u = l.src, c = l.mime;
          u = u || e[o];
          var f = u.split("?").shift().toLowerCase(), p = f.slice(f.lastIndexOf(".") + 1);
          c = c || t.MIME_TYPES[p] || "video/" + p, h.src = u, h.type = c, s.appendChild(h);
        }
        e = s;
      }
      return n = i.call(this, e) || this, n.noSubImage = !0, n._autoUpdate = !0, n._isConnectedToTicker = !1, n._updateFPS = r.updateFPS || 0, n._msToNextUpdate = 0, n.autoPlay = r.autoPlay !== !1, n._load = null, n._resolve = null, n._onCanPlay = n._onCanPlay.bind(n), n._onError = n._onError.bind(n), r.autoLoad !== !1 && n.load(), n;
    }
    return t.prototype.update = function(e) {
      if (!this.destroyed) {
        var r = Ut.shared.elapsedMS * this.source.playbackRate;
        this._msToNextUpdate = Math.floor(this._msToNextUpdate - r), (!this._updateFPS || this._msToNextUpdate <= 0) && (i.prototype.update.call(this), this._msToNextUpdate = this._updateFPS ? Math.floor(1e3 / this._updateFPS) : 0);
      }
    }, t.prototype.load = function() {
      var e = this;
      if (this._load)
        return this._load;
      var r = this.source;
      return (r.readyState === r.HAVE_ENOUGH_DATA || r.readyState === r.HAVE_FUTURE_DATA) && r.width && r.height && (r.complete = !0), r.addEventListener("play", this._onPlayStart.bind(this)), r.addEventListener("pause", this._onPlayStop.bind(this)), this._isSourceReady() ? this._onCanPlay() : (r.addEventListener("canplay", this._onCanPlay), r.addEventListener("canplaythrough", this._onCanPlay), r.addEventListener("error", this._onError, !0)), this._load = new Promise(function(n) {
        e.valid ? n(e) : (e._resolve = n, r.load());
      }), this._load;
    }, t.prototype._onError = function(e) {
      this.source.removeEventListener("error", this._onError, !0), this.onError.emit(e);
    }, t.prototype._isSourcePlaying = function() {
      var e = this.source;
      return !e.paused && !e.ended && this._isSourceReady();
    }, t.prototype._isSourceReady = function() {
      var e = this.source;
      return e.readyState > 2;
    }, t.prototype._onPlayStart = function() {
      this.valid || this._onCanPlay(), this.autoUpdate && !this._isConnectedToTicker && (Ut.shared.add(this.update, this), this._isConnectedToTicker = !0);
    }, t.prototype._onPlayStop = function() {
      this._isConnectedToTicker && (Ut.shared.remove(this.update, this), this._isConnectedToTicker = !1);
    }, t.prototype._onCanPlay = function() {
      var e = this.source;
      e.removeEventListener("canplay", this._onCanPlay), e.removeEventListener("canplaythrough", this._onCanPlay);
      var r = this.valid;
      this.resize(e.videoWidth, e.videoHeight), !r && this._resolve && (this._resolve(this), this._resolve = null), this._isSourcePlaying() ? this._onPlayStart() : this.autoPlay && e.play();
    }, t.prototype.dispose = function() {
      this._isConnectedToTicker && (Ut.shared.remove(this.update, this), this._isConnectedToTicker = !1);
      var e = this.source;
      e && (e.removeEventListener("error", this._onError, !0), e.pause(), e.src = "", e.load()), i.prototype.dispose.call(this);
    }, Object.defineProperty(t.prototype, "autoUpdate", {
      /** Should the base texture automatically update itself, set to true by default. */
      get: function() {
        return this._autoUpdate;
      },
      set: function(e) {
        e !== this._autoUpdate && (this._autoUpdate = e, !this._autoUpdate && this._isConnectedToTicker ? (Ut.shared.remove(this.update, this), this._isConnectedToTicker = !1) : this._autoUpdate && !this._isConnectedToTicker && this._isSourcePlaying() && (Ut.shared.add(this.update, this), this._isConnectedToTicker = !0));
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "updateFPS", {
      /**
       * How many times a second to update the texture from the video. Leave at 0 to update at every render.
       * A lower fps can help performance, as updating the texture at 60fps on a 30ps video may not be efficient.
       */
      get: function() {
        return this._updateFPS;
      },
      set: function(e) {
        e !== this._updateFPS && (this._updateFPS = e);
      },
      enumerable: !1,
      configurable: !0
    }), t.test = function(e, r) {
      return globalThis.HTMLVideoElement && e instanceof HTMLVideoElement || t.TYPES.indexOf(r) > -1;
    }, t.TYPES = ["mp4", "m4v", "webm", "ogg", "ogv", "h264", "avi", "mov"], t.MIME_TYPES = {
      ogv: "video/ogg",
      mov: "video/quicktime",
      m4v: "video/mp4"
    }, t;
  })(er)
), ym = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e) {
      return i.call(this, e) || this;
    }
    return t.test = function(e) {
      return !!globalThis.createImageBitmap && typeof ImageBitmap < "u" && e instanceof ImageBitmap;
    }, t;
  })(er)
);
wa.push(Lu, ym, vm, _m, gm, Si, mm, pm);
var xm = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t() {
      return i !== null && i.apply(this, arguments) || this;
    }
    return t.prototype.upload = function(e, r, n) {
      var s = e.gl;
      s.pixelStorei(s.UNPACK_PREMULTIPLY_ALPHA_WEBGL, r.alphaMode === ge.UNPACK);
      var a = r.realWidth, o = r.realHeight;
      return n.width === a && n.height === o ? s.texSubImage2D(r.target, 0, 0, 0, a, o, r.format, n.type, this.data) : (n.width = a, n.height = o, s.texImage2D(r.target, 0, n.internalFormat, a, o, 0, r.format, n.type, this.data)), !0;
    }, t;
  })(Si)
), Ca = (
  /** @class */
  (function() {
    function i(t, e) {
      this.width = Math.round(t || 100), this.height = Math.round(e || 100), this.stencil = !1, this.depth = !1, this.dirtyId = 0, this.dirtyFormat = 0, this.dirtySize = 0, this.depthTexture = null, this.colorTextures = [], this.glFramebuffers = {}, this.disposeRunner = new Vt("disposeFramebuffer"), this.multisample = St.NONE;
    }
    return Object.defineProperty(i.prototype, "colorTexture", {
      /**
       * Reference to the colorTexture.
       * @readonly
       */
      get: function() {
        return this.colorTextures[0];
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.addColorTexture = function(t, e) {
      return t === void 0 && (t = 0), this.colorTextures[t] = e || new pt(null, {
        scaleMode: ae.NEAREST,
        resolution: 1,
        mipmap: ee.OFF,
        width: this.width,
        height: this.height
      }), this.dirtyId++, this.dirtyFormat++, this;
    }, i.prototype.addDepthTexture = function(t) {
      return this.depthTexture = t || new pt(new xm(null, { width: this.width, height: this.height }), {
        scaleMode: ae.NEAREST,
        resolution: 1,
        width: this.width,
        height: this.height,
        mipmap: ee.OFF,
        format: K.DEPTH_COMPONENT,
        type: ot.UNSIGNED_SHORT
      }), this.dirtyId++, this.dirtyFormat++, this;
    }, i.prototype.enableDepth = function() {
      return this.depth = !0, this.dirtyId++, this.dirtyFormat++, this;
    }, i.prototype.enableStencil = function() {
      return this.stencil = !0, this.dirtyId++, this.dirtyFormat++, this;
    }, i.prototype.resize = function(t, e) {
      if (t = Math.round(t), e = Math.round(e), !(t === this.width && e === this.height)) {
        this.width = t, this.height = e, this.dirtyId++, this.dirtySize++;
        for (var r = 0; r < this.colorTextures.length; r++) {
          var n = this.colorTextures[r], s = n.resolution;
          n.setSize(t / s, e / s);
        }
        if (this.depthTexture) {
          var s = this.depthTexture.resolution;
          this.depthTexture.setSize(t / s, e / s);
        }
      }
    }, i.prototype.dispose = function() {
      this.disposeRunner.emit(this, !1);
    }, i.prototype.destroyDepthTexture = function() {
      this.depthTexture && (this.depthTexture.destroy(), this.depthTexture = null, ++this.dirtyId, ++this.dirtyFormat);
    }, i;
  })()
), Bu = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e) {
      e === void 0 && (e = {});
      var r = this;
      if (typeof e == "number") {
        var n = arguments[0], s = arguments[1], a = arguments[2], o = arguments[3];
        e = { width: n, height: s, scaleMode: a, resolution: o };
      }
      return e.width = e.width || 100, e.height = e.height || 100, e.multisample = e.multisample !== void 0 ? e.multisample : St.NONE, r = i.call(this, null, e) || this, r.mipmap = ee.OFF, r.valid = !0, r.clearColor = [0, 0, 0, 0], r.framebuffer = new Ca(r.realWidth, r.realHeight).addColorTexture(0, r), r.framebuffer.multisample = e.multisample, r.maskStack = [], r.filterStack = [{}], r;
    }
    return t.prototype.resize = function(e, r) {
      this.framebuffer.resize(e * this.resolution, r * this.resolution), this.setRealSize(this.framebuffer.width, this.framebuffer.height);
    }, t.prototype.dispose = function() {
      this.framebuffer.dispose(), i.prototype.dispose.call(this);
    }, t.prototype.destroy = function() {
      i.prototype.destroy.call(this), this.framebuffer.destroyDepthTexture(), this.framebuffer = null;
    }, t;
  })(pt)
), Nu = (
  /** @class */
  (function() {
    function i() {
      this.x0 = 0, this.y0 = 0, this.x1 = 1, this.y1 = 0, this.x2 = 1, this.y2 = 1, this.x3 = 0, this.y3 = 1, this.uvsFloat32 = new Float32Array(8);
    }
    return i.prototype.set = function(t, e, r) {
      var n = e.width, s = e.height;
      if (r) {
        var a = t.width / 2 / n, o = t.height / 2 / s, h = t.x / n + a, l = t.y / s + o;
        r = Pt.add(r, Pt.NW), this.x0 = h + a * Pt.uX(r), this.y0 = l + o * Pt.uY(r), r = Pt.add(r, 2), this.x1 = h + a * Pt.uX(r), this.y1 = l + o * Pt.uY(r), r = Pt.add(r, 2), this.x2 = h + a * Pt.uX(r), this.y2 = l + o * Pt.uY(r), r = Pt.add(r, 2), this.x3 = h + a * Pt.uX(r), this.y3 = l + o * Pt.uY(r);
      } else
        this.x0 = t.x / n, this.y0 = t.y / s, this.x1 = (t.x + t.width) / n, this.y1 = t.y / s, this.x2 = (t.x + t.width) / n, this.y2 = (t.y + t.height) / s, this.x3 = t.x / n, this.y3 = (t.y + t.height) / s;
      this.uvsFloat32[0] = this.x0, this.uvsFloat32[1] = this.y0, this.uvsFloat32[2] = this.x1, this.uvsFloat32[3] = this.y1, this.uvsFloat32[4] = this.x2, this.uvsFloat32[5] = this.y2, this.uvsFloat32[6] = this.x3, this.uvsFloat32[7] = this.y3;
    }, i.prototype.toString = function() {
      return "[@pixi/core:TextureUvs " + ("x0=" + this.x0 + " y0=" + this.y0 + " ") + ("x1=" + this.x1 + " y1=" + this.y1 + " x2=" + this.x2 + " ") + ("y2=" + this.y2 + " x3=" + this.x3 + " y3=" + this.y3) + "]";
    }, i;
  })()
), al = new Nu();
function Vi(i) {
  i.destroy = function() {
  }, i.on = function() {
  }, i.once = function() {
  }, i.emit = function() {
  };
}
var lt = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e, r, n, s, a, o) {
      var h = i.call(this) || this;
      if (h.noFrame = !1, r || (h.noFrame = !0, r = new vt(0, 0, 1, 1)), e instanceof t && (e = e.baseTexture), h.baseTexture = e, h._frame = r, h.trim = s, h.valid = !1, h._uvs = al, h.uvMatrix = null, h.orig = n || r, h._rotate = Number(a || 0), a === !0)
        h._rotate = 2;
      else if (h._rotate % 2 !== 0)
        throw new Error("attempt to use diamond-shaped UVs. If you are sure, set rotation manually");
      return h.defaultAnchor = o ? new bt(o.x, o.y) : new bt(0, 0), h._updateID = 0, h.textureCacheIds = [], e.valid ? h.noFrame ? e.valid && h.onBaseTextureUpdated(e) : h.frame = r : e.once("loaded", h.onBaseTextureUpdated, h), h.noFrame && e.on("update", h.onBaseTextureUpdated, h), h;
    }
    return t.prototype.update = function() {
      this.baseTexture.resource && this.baseTexture.resource.update();
    }, t.prototype.onBaseTextureUpdated = function(e) {
      if (this.noFrame) {
        if (!this.baseTexture.valid)
          return;
        this._frame.width = e.width, this._frame.height = e.height, this.valid = !0, this.updateUvs();
      } else
        this.frame = this._frame;
      this.emit("update", this);
    }, t.prototype.destroy = function(e) {
      if (this.baseTexture) {
        if (e) {
          var r = this.baseTexture.resource;
          r && r.url && Ge[r.url] && t.removeFromCache(r.url), this.baseTexture.destroy();
        }
        this.baseTexture.off("loaded", this.onBaseTextureUpdated, this), this.baseTexture.off("update", this.onBaseTextureUpdated, this), this.baseTexture = null;
      }
      this._frame = null, this._uvs = null, this.trim = null, this.orig = null, this.valid = !1, t.removeFromCache(this), this.textureCacheIds = null;
    }, t.prototype.clone = function() {
      var e = this._frame.clone(), r = this._frame === this.orig ? e : this.orig.clone(), n = new t(this.baseTexture, !this.noFrame && e, r, this.trim && this.trim.clone(), this.rotate, this.defaultAnchor);
      return this.noFrame && (n._frame = e), n;
    }, t.prototype.updateUvs = function() {
      this._uvs === al && (this._uvs = new Nu()), this._uvs.set(this._frame, this.baseTexture, this.rotate), this._updateID++;
    }, t.from = function(e, r, n) {
      r === void 0 && (r = {}), n === void 0 && (n = it.STRICT_TEXTURE_CACHE);
      var s = typeof e == "string", a = null;
      if (s)
        a = e;
      else if (e instanceof pt) {
        if (!e.cacheId) {
          var o = r && r.pixiIdPrefix || "pixiid";
          e.cacheId = o + "-" + wr(), pt.addToCache(e, e.cacheId);
        }
        a = e.cacheId;
      } else {
        if (!e._pixiId) {
          var o = r && r.pixiIdPrefix || "pixiid";
          e._pixiId = o + "_" + wr();
        }
        a = e._pixiId;
      }
      var h = Ge[a];
      if (s && n && !h)
        throw new Error('The cacheId "' + a + '" does not exist in TextureCache.');
      return !h && !(e instanceof pt) ? (r.resolution || (r.resolution = bn(e)), h = new t(new pt(e, r)), h.baseTexture.cacheId = a, pt.addToCache(h.baseTexture, a), t.addToCache(h, a)) : !h && e instanceof pt && (h = new t(e), t.addToCache(h, a)), h;
    }, t.fromURL = function(e, r) {
      var n = Object.assign({ autoLoad: !1 }, r == null ? void 0 : r.resourceOptions), s = t.from(e, Object.assign({ resourceOptions: n }, r), !1), a = s.baseTexture.resource;
      return s.baseTexture.valid ? Promise.resolve(s) : a.load().then(function() {
        return Promise.resolve(s);
      });
    }, t.fromBuffer = function(e, r, n, s) {
      return new t(pt.fromBuffer(e, r, n, s));
    }, t.fromLoader = function(e, r, n, s) {
      var a = new pt(e, Object.assign({
        scaleMode: it.SCALE_MODE,
        resolution: bn(r)
      }, s)), o = a.resource;
      o instanceof Lu && (o.url = r);
      var h = new t(a);
      return n || (n = r), pt.addToCache(h.baseTexture, n), t.addToCache(h, n), n !== r && (pt.addToCache(h.baseTexture, r), t.addToCache(h, r)), h.baseTexture.valid ? Promise.resolve(h) : new Promise(function(l) {
        h.baseTexture.once("loaded", function() {
          return l(h);
        });
      });
    }, t.addToCache = function(e, r) {
      r && (e.textureCacheIds.indexOf(r) === -1 && e.textureCacheIds.push(r), Ge[r] && console.warn("Texture added to the cache with an id [" + r + "] that already had an entry"), Ge[r] = e);
    }, t.removeFromCache = function(e) {
      if (typeof e == "string") {
        var r = Ge[e];
        if (r) {
          var n = r.textureCacheIds.indexOf(e);
          return n > -1 && r.textureCacheIds.splice(n, 1), delete Ge[e], r;
        }
      } else if (e && e.textureCacheIds) {
        for (var s = 0; s < e.textureCacheIds.length; ++s)
          Ge[e.textureCacheIds[s]] === e && delete Ge[e.textureCacheIds[s]];
        return e.textureCacheIds.length = 0, e;
      }
      return null;
    }, Object.defineProperty(t.prototype, "resolution", {
      /**
       * Returns resolution of baseTexture
       * @readonly
       */
      get: function() {
        return this.baseTexture.resolution;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "frame", {
      /**
       * The frame specifies the region of the base texture that this texture uses.
       * Please call `updateUvs()` after you change coordinates of `frame` manually.
       */
      get: function() {
        return this._frame;
      },
      set: function(e) {
        this._frame = e, this.noFrame = !1;
        var r = e.x, n = e.y, s = e.width, a = e.height, o = r + s > this.baseTexture.width, h = n + a > this.baseTexture.height;
        if (o || h) {
          var l = o && h ? "and" : "or", u = "X: " + r + " + " + s + " = " + (r + s) + " > " + this.baseTexture.width, c = "Y: " + n + " + " + a + " = " + (n + a) + " > " + this.baseTexture.height;
          throw new Error("Texture Error: frame does not fit inside the base Texture dimensions: " + (u + " " + l + " " + c));
        }
        this.valid = s && a && this.baseTexture.valid, !this.trim && !this.rotate && (this.orig = e), this.valid && this.updateUvs();
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "rotate", {
      /**
       * Indicates whether the texture is rotated inside the atlas
       * set to 2 to compensate for texture packer rotation
       * set to 6 to compensate for spine packer rotation
       * can be used to rotate or mirror sprites
       * See {@link PIXI.groupD8} for explanation
       */
      get: function() {
        return this._rotate;
      },
      set: function(e) {
        this._rotate = e, this.valid && this.updateUvs();
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "width", {
      /** The width of the Texture in pixels. */
      get: function() {
        return this.orig.width;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "height", {
      /** The height of the Texture in pixels. */
      get: function() {
        return this.orig.height;
      },
      enumerable: !1,
      configurable: !0
    }), t.prototype.castToBaseTexture = function() {
      return this.baseTexture;
    }, Object.defineProperty(t, "EMPTY", {
      /** An empty texture, used often to not have to create multiple empty textures. Can not be destroyed. */
      get: function() {
        return t._EMPTY || (t._EMPTY = new t(new pt()), Vi(t._EMPTY), Vi(t._EMPTY.baseTexture)), t._EMPTY;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t, "WHITE", {
      /** A white texture of 16x16 size, used for graphics and other things Can not be destroyed. */
      get: function() {
        if (!t._WHITE) {
          var e = it.ADAPTER.createCanvas(16, 16), r = e.getContext("2d");
          e.width = 16, e.height = 16, r.fillStyle = "white", r.fillRect(0, 0, 16, 16), t._WHITE = new t(pt.from(e)), Vi(t._WHITE), Vi(t._WHITE.baseTexture);
        }
        return t._WHITE;
      },
      enumerable: !1,
      configurable: !0
    }), t;
  })(ir)
), Pr = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e, r) {
      var n = i.call(this, e, r) || this;
      return n.valid = !0, n.filterFrame = null, n.filterPoolKey = null, n.updateUvs(), n;
    }
    return Object.defineProperty(t.prototype, "framebuffer", {
      /**
       * Shortcut to `this.baseTexture.framebuffer`, saves baseTexture cast.
       * @readonly
       */
      get: function() {
        return this.baseTexture.framebuffer;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "multisample", {
      /**
       * Shortcut to `this.framebuffer.multisample`.
       * @default PIXI.MSAA_QUALITY.NONE
       */
      get: function() {
        return this.framebuffer.multisample;
      },
      set: function(e) {
        this.framebuffer.multisample = e;
      },
      enumerable: !1,
      configurable: !0
    }), t.prototype.resize = function(e, r, n) {
      n === void 0 && (n = !0);
      var s = this.baseTexture.resolution, a = Math.round(e * s) / s, o = Math.round(r * s) / s;
      this.valid = a > 0 && o > 0, this._frame.width = this.orig.width = a, this._frame.height = this.orig.height = o, n && this.baseTexture.resize(a, o), this.updateUvs();
    }, t.prototype.setResolution = function(e) {
      var r = this.baseTexture;
      r.resolution !== e && (r.setResolution(e), this.resize(r.width, r.height, !1));
    }, t.create = function(e) {
      for (var r = arguments, n = [], s = 1; s < arguments.length; s++)
        n[s - 1] = r[s];
      return typeof e == "number" && (me("6.0.0", "Arguments (width, height, scaleMode, resolution) have been deprecated."), e = {
        width: e,
        height: n[0],
        scaleMode: n[1],
        resolution: n[2]
      }), new t(new Bu(e));
    }, t;
  })(lt)
), bm = (
  /** @class */
  (function() {
    function i(t) {
      this.texturePool = {}, this.textureOptions = t || {}, this.enableFullScreen = !1, this._pixelsWidth = 0, this._pixelsHeight = 0;
    }
    return i.prototype.createTexture = function(t, e, r) {
      r === void 0 && (r = St.NONE);
      var n = new Bu(Object.assign({
        width: t,
        height: e,
        resolution: 1,
        multisample: r
      }, this.textureOptions));
      return new Pr(n);
    }, i.prototype.getOptimalTexture = function(t, e, r, n) {
      r === void 0 && (r = 1), n === void 0 && (n = St.NONE);
      var s;
      t = Math.ceil(t * r - 1e-6), e = Math.ceil(e * r - 1e-6), !this.enableFullScreen || t !== this._pixelsWidth || e !== this._pixelsHeight ? (t = xn(t), e = xn(e), s = ((t & 65535) << 16 | e & 65535) >>> 0, n > 1 && (s += n * 4294967296)) : s = n > 1 ? -n : -1, this.texturePool[s] || (this.texturePool[s] = []);
      var a = this.texturePool[s].pop();
      return a || (a = this.createTexture(t, e, n)), a.filterPoolKey = s, a.setResolution(r), a;
    }, i.prototype.getFilterTexture = function(t, e, r) {
      var n = this.getOptimalTexture(t.width, t.height, e || t.resolution, r || St.NONE);
      return n.filterFrame = t.filterFrame, n;
    }, i.prototype.returnTexture = function(t) {
      var e = t.filterPoolKey;
      t.filterFrame = null, this.texturePool[e].push(t);
    }, i.prototype.returnFilterTexture = function(t) {
      this.returnTexture(t);
    }, i.prototype.clear = function(t) {
      if (t = t !== !1, t)
        for (var e in this.texturePool) {
          var r = this.texturePool[e];
          if (r)
            for (var n = 0; n < r.length; n++)
              r[n].destroy(!0);
        }
      this.texturePool = {};
    }, i.prototype.setScreenSize = function(t) {
      if (!(t.width === this._pixelsWidth && t.height === this._pixelsHeight)) {
        this.enableFullScreen = t.width > 0 && t.height > 0;
        for (var e in this.texturePool)
          if (Number(e) < 0) {
            var r = this.texturePool[e];
            if (r)
              for (var n = 0; n < r.length; n++)
                r[n].destroy(!0);
            this.texturePool[e] = [];
          }
        this._pixelsWidth = t.width, this._pixelsHeight = t.height;
      }
    }, i.SCREEN_KEY = -1, i;
  })()
), ol = (
  /** @class */
  (function() {
    function i(t, e, r, n, s, a, o) {
      e === void 0 && (e = 0), r === void 0 && (r = !1), n === void 0 && (n = ot.FLOAT), this.buffer = t, this.size = e, this.normalized = r, this.type = n, this.stride = s, this.start = a, this.instance = o;
    }
    return i.prototype.destroy = function() {
      this.buffer = null;
    }, i.from = function(t, e, r, n, s) {
      return new i(t, e, r, n, s);
    }, i;
  })()
), Tm = 0, Bt = (
  /** @class */
  (function() {
    function i(t, e, r) {
      e === void 0 && (e = !0), r === void 0 && (r = !1), this.data = t || new Float32Array(1), this._glBuffers = {}, this._updateID = 0, this.index = r, this.static = e, this.id = Tm++, this.disposeRunner = new Vt("disposeBuffer");
    }
    return i.prototype.update = function(t) {
      t instanceof Array && (t = new Float32Array(t)), this.data = t || this.data, this._updateID++;
    }, i.prototype.dispose = function() {
      this.disposeRunner.emit(this, !1);
    }, i.prototype.destroy = function() {
      this.dispose(), this.data = null;
    }, Object.defineProperty(i.prototype, "index", {
      get: function() {
        return this.type === Re.ELEMENT_ARRAY_BUFFER;
      },
      /**
       * Flags whether this is an index buffer.
       *
       * Index buffers are of type `ELEMENT_ARRAY_BUFFER`. Note that setting this property to false will make
       * the buffer of type `ARRAY_BUFFER`.
       *
       * For backwards compatibility.
       */
      set: function(t) {
        this.type = t ? Re.ELEMENT_ARRAY_BUFFER : Re.ARRAY_BUFFER;
      },
      enumerable: !1,
      configurable: !0
    }), i.from = function(t) {
      return t instanceof Array && (t = new Float32Array(t)), new i(t);
    }, i;
  })()
), Em = {
  Float32Array,
  Uint32Array,
  Int32Array,
  Uint8Array
};
function Sm(i, t) {
  for (var e = 0, r = 0, n = {}, s = 0; s < i.length; s++)
    r += t[s], e += i[s].length;
  for (var a = new ArrayBuffer(e * 4), o = null, h = 0, s = 0; s < i.length; s++) {
    var l = t[s], u = i[s], c = Iu(u);
    n[c] || (n[c] = new Em[c](a)), o = n[c];
    for (var f = 0; f < u.length; f++) {
      var p = (f / l | 0) * r + h, v = f % l;
      o[p + v] = u[f];
    }
    h += l;
  }
  return new Float32Array(a);
}
var hl = { 5126: 4, 5123: 2, 5121: 1 }, wm = 0, Pm = {
  Float32Array,
  Uint32Array,
  Int32Array,
  Uint8Array,
  Uint16Array
}, wi = (
  /** @class */
  (function() {
    function i(t, e) {
      t === void 0 && (t = []), e === void 0 && (e = {}), this.buffers = t, this.indexBuffer = null, this.attributes = e, this.glVertexArrayObjects = {}, this.id = wm++, this.instanced = !1, this.instanceCount = 1, this.disposeRunner = new Vt("disposeGeometry"), this.refCount = 0;
    }
    return i.prototype.addAttribute = function(t, e, r, n, s, a, o, h) {
      if (r === void 0 && (r = 0), n === void 0 && (n = !1), h === void 0 && (h = !1), !e)
        throw new Error("You must pass a buffer when creating an attribute");
      e instanceof Bt || (e instanceof Array && (e = new Float32Array(e)), e = new Bt(e));
      var l = t.split("|");
      if (l.length > 1) {
        for (var u = 0; u < l.length; u++)
          this.addAttribute(l[u], e, r, n, s);
        return this;
      }
      var c = this.buffers.indexOf(e);
      return c === -1 && (this.buffers.push(e), c = this.buffers.length - 1), this.attributes[t] = new ol(c, r, n, s, a, o, h), this.instanced = this.instanced || h, this;
    }, i.prototype.getAttribute = function(t) {
      return this.attributes[t];
    }, i.prototype.getBuffer = function(t) {
      return this.buffers[this.getAttribute(t).buffer];
    }, i.prototype.addIndex = function(t) {
      return t instanceof Bt || (t instanceof Array && (t = new Uint16Array(t)), t = new Bt(t)), t.type = Re.ELEMENT_ARRAY_BUFFER, this.indexBuffer = t, this.buffers.indexOf(t) === -1 && this.buffers.push(t), this;
    }, i.prototype.getIndex = function() {
      return this.indexBuffer;
    }, i.prototype.interleave = function() {
      if (this.buffers.length === 1 || this.buffers.length === 2 && this.indexBuffer)
        return this;
      var t = [], e = [], r = new Bt(), n;
      for (n in this.attributes) {
        var s = this.attributes[n], a = this.buffers[s.buffer];
        t.push(a.data), e.push(s.size * hl[s.type] / 4), s.buffer = 0;
      }
      for (r.data = Sm(t, e), n = 0; n < this.buffers.length; n++)
        this.buffers[n] !== this.indexBuffer && this.buffers[n].destroy();
      return this.buffers = [r], this.indexBuffer && this.buffers.push(this.indexBuffer), this;
    }, i.prototype.getSize = function() {
      for (var t in this.attributes) {
        var e = this.attributes[t], r = this.buffers[e.buffer];
        return r.data.length / (e.stride / 4 || e.size);
      }
      return 0;
    }, i.prototype.dispose = function() {
      this.disposeRunner.emit(this, !1);
    }, i.prototype.destroy = function() {
      this.dispose(), this.buffers = null, this.indexBuffer = null, this.attributes = null;
    }, i.prototype.clone = function() {
      for (var t = new i(), e = 0; e < this.buffers.length; e++)
        t.buffers[e] = new Bt(this.buffers[e].data.slice(0));
      for (var e in this.attributes) {
        var r = this.attributes[e];
        t.attributes[e] = new ol(r.buffer, r.size, r.normalized, r.type, r.stride, r.start, r.instance);
      }
      return this.indexBuffer && (t.indexBuffer = t.buffers[this.buffers.indexOf(this.indexBuffer)], t.indexBuffer.type = Re.ELEMENT_ARRAY_BUFFER), t;
    }, i.merge = function(t) {
      for (var e = new i(), r = [], n = [], s = [], a, o = 0; o < t.length; o++) {
        a = t[o];
        for (var h = 0; h < a.buffers.length; h++)
          n[h] = n[h] || 0, n[h] += a.buffers[h].data.length, s[h] = 0;
      }
      for (var o = 0; o < a.buffers.length; o++)
        r[o] = new Pm[Iu(a.buffers[o].data)](n[o]), e.buffers[o] = new Bt(r[o]);
      for (var o = 0; o < t.length; o++) {
        a = t[o];
        for (var h = 0; h < a.buffers.length; h++)
          r[h].set(a.buffers[h].data, s[h]), s[h] += a.buffers[h].data.length;
      }
      if (e.attributes = a.attributes, a.indexBuffer) {
        e.indexBuffer = e.buffers[a.buffers.indexOf(a.indexBuffer)], e.indexBuffer.type = Re.ELEMENT_ARRAY_BUFFER;
        for (var l = 0, u = 0, c = 0, f = 0, o = 0; o < a.buffers.length; o++)
          if (a.buffers[o] !== a.indexBuffer) {
            f = o;
            break;
          }
        for (var o in a.attributes) {
          var p = a.attributes[o];
          (p.buffer | 0) === f && (u += p.size * hl[p.type] / 4);
        }
        for (var o = 0; o < t.length; o++) {
          for (var v = t[o].indexBuffer.data, h = 0; h < v.length; h++)
            e.indexBuffer.data[h + c] += l;
          l += t[o].buffers[f].data.length / u, c += v.length;
        }
      }
      return e;
    }, i;
  })()
), Mm = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t() {
      var e = i.call(this) || this;
      return e.addAttribute("aVertexPosition", new Float32Array([
        0,
        0,
        1,
        0,
        1,
        1,
        0,
        1
      ])).addIndex([0, 1, 3, 2]), e;
    }
    return t;
  })(wi)
), Uu = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t() {
      var e = i.call(this) || this;
      return e.vertices = new Float32Array([
        -1,
        -1,
        1,
        -1,
        1,
        1,
        -1,
        1
      ]), e.uvs = new Float32Array([
        0,
        0,
        1,
        0,
        1,
        1,
        0,
        1
      ]), e.vertexBuffer = new Bt(e.vertices), e.uvBuffer = new Bt(e.uvs), e.addAttribute("aVertexPosition", e.vertexBuffer).addAttribute("aTextureCoord", e.uvBuffer).addIndex([0, 1, 2, 0, 2, 3]), e;
    }
    return t.prototype.map = function(e, r) {
      var n = 0, s = 0;
      return this.uvs[0] = n, this.uvs[1] = s, this.uvs[2] = n + r.width / e.width, this.uvs[3] = s, this.uvs[4] = n + r.width / e.width, this.uvs[5] = s + r.height / e.height, this.uvs[6] = n, this.uvs[7] = s + r.height / e.height, n = r.x, s = r.y, this.vertices[0] = n, this.vertices[1] = s, this.vertices[2] = n + r.width, this.vertices[3] = s, this.vertices[4] = n + r.width, this.vertices[5] = s + r.height, this.vertices[6] = n, this.vertices[7] = s + r.height, this.invalidate(), this;
    }, t.prototype.invalidate = function() {
      return this.vertexBuffer._updateID++, this.uvBuffer._updateID++, this;
    }, t;
  })(wi)
), Cm = 0, Sr = (
  /** @class */
  (function() {
    function i(t, e, r) {
      this.group = !0, this.syncUniforms = {}, this.dirtyId = 0, this.id = Cm++, this.static = !!e, this.ubo = !!r, t instanceof Bt ? (this.buffer = t, this.buffer.type = Re.UNIFORM_BUFFER, this.autoManage = !1, this.ubo = !0) : (this.uniforms = t, this.ubo && (this.buffer = new Bt(new Float32Array(1)), this.buffer.type = Re.UNIFORM_BUFFER, this.autoManage = !0));
    }
    return i.prototype.update = function() {
      this.dirtyId++, !this.autoManage && this.buffer && this.buffer.update();
    }, i.prototype.add = function(t, e, r) {
      if (!this.ubo)
        this.uniforms[t] = new i(e, r);
      else
        throw new Error("[UniformGroup] uniform groups in ubo mode cannot be modified, or have uniform groups nested in them");
    }, i.from = function(t, e, r) {
      return new i(t, e, r);
    }, i.uboFrom = function(t, e) {
      return new i(t, e ?? !0, !0);
    }, i;
  })()
), Am = (
  /** @class */
  (function() {
    function i() {
      this.renderTexture = null, this.target = null, this.legacy = !1, this.resolution = 1, this.multisample = St.NONE, this.sourceFrame = new vt(), this.destinationFrame = new vt(), this.bindingSourceFrame = new vt(), this.bindingDestinationFrame = new vt(), this.filters = [], this.transform = null;
    }
    return i.prototype.clear = function() {
      this.target = null, this.filters = null, this.renderTexture = null;
    }, i;
  })()
), Hi = [new bt(), new bt(), new bt(), new bt()], Ws = new At(), Im = (
  /** @class */
  (function() {
    function i(t) {
      this.renderer = t, this.defaultFilterStack = [{}], this.texturePool = new bm(), this.texturePool.setScreenSize(t.view), this.statePool = [], this.quad = new Mm(), this.quadUv = new Uu(), this.tempRect = new vt(), this.activeState = {}, this.globalUniforms = new Sr({
        outputFrame: new vt(),
        inputSize: new Float32Array(4),
        inputPixel: new Float32Array(4),
        inputClamp: new Float32Array(4),
        resolution: 1,
        // legacy variables
        filterArea: new Float32Array(4),
        filterClamp: new Float32Array(4)
      }, !0), this.forceClear = !1, this.useMaxPadding = !1;
    }
    return i.prototype.push = function(t, e) {
      for (var r, n, s = this.renderer, a = this.defaultFilterStack, o = this.statePool.pop() || new Am(), h = this.renderer.renderTexture, l = e[0].resolution, u = e[0].multisample, c = e[0].padding, f = e[0].autoFit, p = (r = e[0].legacy) !== null && r !== void 0 ? r : !0, v = 1; v < e.length; v++) {
        var m = e[v];
        l = Math.min(l, m.resolution), u = Math.min(u, m.multisample), c = this.useMaxPadding ? Math.max(c, m.padding) : c + m.padding, f = f && m.autoFit, p = p || ((n = m.legacy) !== null && n !== void 0 ? n : !0);
      }
      a.length === 1 && (this.defaultFilterStack[0].renderTexture = h.current), a.push(o), o.resolution = l, o.multisample = u, o.legacy = p, o.target = t, o.sourceFrame.copyFrom(t.filterArea || t.getBounds(!0)), o.sourceFrame.pad(c);
      var d = this.tempRect.copyFrom(h.sourceFrame);
      s.projection.transform && this.transformAABB(Ws.copyFrom(s.projection.transform).invert(), d), f ? (o.sourceFrame.fit(d), (o.sourceFrame.width <= 0 || o.sourceFrame.height <= 0) && (o.sourceFrame.width = 0, o.sourceFrame.height = 0)) : o.sourceFrame.intersects(d) || (o.sourceFrame.width = 0, o.sourceFrame.height = 0), this.roundFrame(o.sourceFrame, h.current ? h.current.resolution : s.resolution, h.sourceFrame, h.destinationFrame, s.projection.transform), o.renderTexture = this.getOptimalFilterTexture(o.sourceFrame.width, o.sourceFrame.height, l, u), o.filters = e, o.destinationFrame.width = o.renderTexture.width, o.destinationFrame.height = o.renderTexture.height;
      var x = this.tempRect;
      x.x = 0, x.y = 0, x.width = o.sourceFrame.width, x.height = o.sourceFrame.height, o.renderTexture.filterFrame = o.sourceFrame, o.bindingSourceFrame.copyFrom(h.sourceFrame), o.bindingDestinationFrame.copyFrom(h.destinationFrame), o.transform = s.projection.transform, s.projection.transform = null, h.bind(o.renderTexture, o.sourceFrame, x), s.framebuffer.clear(0, 0, 0, 0);
    }, i.prototype.pop = function() {
      var t = this.defaultFilterStack, e = t.pop(), r = e.filters;
      this.activeState = e;
      var n = this.globalUniforms.uniforms;
      n.outputFrame = e.sourceFrame, n.resolution = e.resolution;
      var s = n.inputSize, a = n.inputPixel, o = n.inputClamp;
      if (s[0] = e.destinationFrame.width, s[1] = e.destinationFrame.height, s[2] = 1 / s[0], s[3] = 1 / s[1], a[0] = Math.round(s[0] * e.resolution), a[1] = Math.round(s[1] * e.resolution), a[2] = 1 / a[0], a[3] = 1 / a[1], o[0] = 0.5 * a[2], o[1] = 0.5 * a[3], o[2] = e.sourceFrame.width * s[2] - 0.5 * a[2], o[3] = e.sourceFrame.height * s[3] - 0.5 * a[3], e.legacy) {
        var h = n.filterArea;
        h[0] = e.destinationFrame.width, h[1] = e.destinationFrame.height, h[2] = e.sourceFrame.x, h[3] = e.sourceFrame.y, n.filterClamp = n.inputClamp;
      }
      this.globalUniforms.update();
      var l = t[t.length - 1];
      if (this.renderer.framebuffer.blit(), r.length === 1)
        r[0].apply(this, e.renderTexture, l.renderTexture, pe.BLEND, e), this.returnFilterTexture(e.renderTexture);
      else {
        var u = e.renderTexture, c = this.getOptimalFilterTexture(u.width, u.height, e.resolution);
        c.filterFrame = u.filterFrame;
        var f = 0;
        for (f = 0; f < r.length - 1; ++f) {
          f === 1 && e.multisample > 1 && (c = this.getOptimalFilterTexture(u.width, u.height, e.resolution), c.filterFrame = u.filterFrame), r[f].apply(this, u, c, pe.CLEAR, e);
          var p = u;
          u = c, c = p;
        }
        r[f].apply(this, u, l.renderTexture, pe.BLEND, e), f > 1 && e.multisample > 1 && this.returnFilterTexture(e.renderTexture), this.returnFilterTexture(u), this.returnFilterTexture(c);
      }
      e.clear(), this.statePool.push(e);
    }, i.prototype.bindAndClear = function(t, e) {
      e === void 0 && (e = pe.CLEAR);
      var r = this.renderer, n = r.renderTexture, s = r.state;
      if (t === this.defaultFilterStack[this.defaultFilterStack.length - 1].renderTexture ? this.renderer.projection.transform = this.activeState.transform : this.renderer.projection.transform = null, t && t.filterFrame) {
        var a = this.tempRect;
        a.x = 0, a.y = 0, a.width = t.filterFrame.width, a.height = t.filterFrame.height, n.bind(t, t.filterFrame, a);
      } else t !== this.defaultFilterStack[this.defaultFilterStack.length - 1].renderTexture ? n.bind(t) : this.renderer.renderTexture.bind(t, this.activeState.bindingSourceFrame, this.activeState.bindingDestinationFrame);
      var o = s.stateId & 1 || this.forceClear;
      (e === pe.CLEAR || e === pe.BLIT && o) && this.renderer.framebuffer.clear(0, 0, 0, 0);
    }, i.prototype.applyFilter = function(t, e, r, n) {
      var s = this.renderer;
      s.state.set(t.state), this.bindAndClear(r, n), t.uniforms.uSampler = e, t.uniforms.filterGlobals = this.globalUniforms, s.shader.bind(t), t.legacy = !!t.program.attributeData.aTextureCoord, t.legacy ? (this.quadUv.map(e._frame, e.filterFrame), s.geometry.bind(this.quadUv), s.geometry.draw(ve.TRIANGLES)) : (s.geometry.bind(this.quad), s.geometry.draw(ve.TRIANGLE_STRIP));
    }, i.prototype.calculateSpriteMatrix = function(t, e) {
      var r = this.activeState, n = r.sourceFrame, s = r.destinationFrame, a = e._texture.orig, o = t.set(s.width, 0, 0, s.height, n.x, n.y), h = e.worldTransform.copyTo(At.TEMP_MATRIX);
      return h.invert(), o.prepend(h), o.scale(1 / a.width, 1 / a.height), o.translate(e.anchor.x, e.anchor.y), o;
    }, i.prototype.destroy = function() {
      this.renderer = null, this.texturePool.clear(!1);
    }, i.prototype.getOptimalFilterTexture = function(t, e, r, n) {
      return r === void 0 && (r = 1), n === void 0 && (n = St.NONE), this.texturePool.getOptimalTexture(t, e, r, n);
    }, i.prototype.getFilterTexture = function(t, e, r) {
      if (typeof t == "number") {
        var n = t;
        t = e, e = n;
      }
      t = t || this.activeState.renderTexture;
      var s = this.texturePool.getOptimalTexture(t.width, t.height, e || t.resolution, r || St.NONE);
      return s.filterFrame = t.filterFrame, s;
    }, i.prototype.returnFilterTexture = function(t) {
      this.texturePool.returnTexture(t);
    }, i.prototype.emptyPool = function() {
      this.texturePool.clear(!0);
    }, i.prototype.resize = function() {
      this.texturePool.setScreenSize(this.renderer.view);
    }, i.prototype.transformAABB = function(t, e) {
      var r = Hi[0], n = Hi[1], s = Hi[2], a = Hi[3];
      r.set(e.left, e.top), n.set(e.left, e.bottom), s.set(e.right, e.top), a.set(e.right, e.bottom), t.apply(r, r), t.apply(n, n), t.apply(s, s), t.apply(a, a);
      var o = Math.min(r.x, n.x, s.x, a.x), h = Math.min(r.y, n.y, s.y, a.y), l = Math.max(r.x, n.x, s.x, a.x), u = Math.max(r.y, n.y, s.y, a.y);
      e.x = o, e.y = h, e.width = l - o, e.height = u - h;
    }, i.prototype.roundFrame = function(t, e, r, n, s) {
      if (!(t.width <= 0 || t.height <= 0 || r.width <= 0 || r.height <= 0)) {
        if (s) {
          var a = s.a, o = s.b, h = s.c, l = s.d;
          if ((Math.abs(o) > 1e-4 || Math.abs(h) > 1e-4) && (Math.abs(a) > 1e-4 || Math.abs(l) > 1e-4))
            return;
        }
        s = s ? Ws.copyFrom(s) : Ws.identity(), s.translate(-r.x, -r.y).scale(n.width / r.width, n.height / r.height).translate(n.x, n.y), this.transformAABB(s, t), t.ceil(e), this.transformAABB(s.invert(), t);
      }
    }, i;
  })()
), On = (
  /** @class */
  (function() {
    function i(t) {
      this.renderer = t;
    }
    return i.prototype.flush = function() {
    }, i.prototype.destroy = function() {
      this.renderer = null;
    }, i.prototype.start = function() {
    }, i.prototype.stop = function() {
      this.flush();
    }, i.prototype.render = function(t) {
    }, i;
  })()
), Rm = (
  /** @class */
  (function() {
    function i(t) {
      this.renderer = t, this.emptyRenderer = new On(t), this.currentRenderer = this.emptyRenderer;
    }
    return i.prototype.setObjectRenderer = function(t) {
      this.currentRenderer !== t && (this.currentRenderer.stop(), this.currentRenderer = t, this.currentRenderer.start());
    }, i.prototype.flush = function() {
      this.setObjectRenderer(this.emptyRenderer);
    }, i.prototype.reset = function() {
      this.setObjectRenderer(this.emptyRenderer);
    }, i.prototype.copyBoundTextures = function(t, e) {
      for (var r = this.renderer.texture.boundTextures, n = e - 1; n >= 0; --n)
        t[n] = r[n] || null, t[n] && (t[n]._batchLocation = n);
    }, i.prototype.boundArray = function(t, e, r, n) {
      for (var s = t.elements, a = t.ids, o = t.count, h = 0, l = 0; l < o; l++) {
        var u = s[l], c = u._batchLocation;
        if (c >= 0 && c < n && e[c] === u) {
          a[l] = c;
          continue;
        }
        for (; h < n; ) {
          var f = e[h];
          if (f && f._batchEnabled === r && f._batchLocation === h) {
            h++;
            continue;
          }
          a[l] = h, u._batchLocation = h, e[h] = u;
          break;
        }
      }
    }, i.prototype.destroy = function() {
      this.renderer = null;
    }, i;
  })()
), ll = 0, Om = (
  /** @class */
  (function() {
    function i(t) {
      this.renderer = t, this.webGLVersion = 1, this.extensions = {}, this.supports = {
        uint32Indices: !1
      }, this.handleContextLost = this.handleContextLost.bind(this), this.handleContextRestored = this.handleContextRestored.bind(this), t.view.addEventListener("webglcontextlost", this.handleContextLost, !1), t.view.addEventListener("webglcontextrestored", this.handleContextRestored, !1);
    }
    return Object.defineProperty(i.prototype, "isLost", {
      /**
       * `true` if the context is lost
       * @readonly
       */
      get: function() {
        return !this.gl || this.gl.isContextLost();
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.contextChange = function(t) {
      this.gl = t, this.renderer.gl = t, this.renderer.CONTEXT_UID = ll++;
    }, i.prototype.initFromContext = function(t) {
      this.gl = t, this.validateContext(t), this.renderer.gl = t, this.renderer.CONTEXT_UID = ll++, this.renderer.runners.contextChange.emit(t);
    }, i.prototype.initFromOptions = function(t) {
      var e = this.createContext(this.renderer.view, t);
      this.initFromContext(e);
    }, i.prototype.createContext = function(t, e) {
      var r;
      if (it.PREFER_ENV >= je.WEBGL2 && (r = t.getContext("webgl2", e)), r)
        this.webGLVersion = 2;
      else if (this.webGLVersion = 1, r = t.getContext("webgl", e) || t.getContext("experimental-webgl", e), !r)
        throw new Error("This browser does not support WebGL. Try using the canvas renderer");
      return this.gl = r, this.getExtensions(), this.gl;
    }, i.prototype.getExtensions = function() {
      var t = this.gl, e = {
        loseContext: t.getExtension("WEBGL_lose_context"),
        anisotropicFiltering: t.getExtension("EXT_texture_filter_anisotropic"),
        floatTextureLinear: t.getExtension("OES_texture_float_linear"),
        s3tc: t.getExtension("WEBGL_compressed_texture_s3tc"),
        s3tc_sRGB: t.getExtension("WEBGL_compressed_texture_s3tc_srgb"),
        etc: t.getExtension("WEBGL_compressed_texture_etc"),
        etc1: t.getExtension("WEBGL_compressed_texture_etc1"),
        pvrtc: t.getExtension("WEBGL_compressed_texture_pvrtc") || t.getExtension("WEBKIT_WEBGL_compressed_texture_pvrtc"),
        atc: t.getExtension("WEBGL_compressed_texture_atc"),
        astc: t.getExtension("WEBGL_compressed_texture_astc")
      };
      this.webGLVersion === 1 ? Object.assign(this.extensions, e, {
        drawBuffers: t.getExtension("WEBGL_draw_buffers"),
        depthTexture: t.getExtension("WEBGL_depth_texture"),
        vertexArrayObject: t.getExtension("OES_vertex_array_object") || t.getExtension("MOZ_OES_vertex_array_object") || t.getExtension("WEBKIT_OES_vertex_array_object"),
        uint32ElementIndex: t.getExtension("OES_element_index_uint"),
        // Floats and half-floats
        floatTexture: t.getExtension("OES_texture_float"),
        floatTextureLinear: t.getExtension("OES_texture_float_linear"),
        textureHalfFloat: t.getExtension("OES_texture_half_float"),
        textureHalfFloatLinear: t.getExtension("OES_texture_half_float_linear")
      }) : this.webGLVersion === 2 && Object.assign(this.extensions, e, {
        // Floats and half-floats
        colorBufferFloat: t.getExtension("EXT_color_buffer_float")
      });
    }, i.prototype.handleContextLost = function(t) {
      var e = this;
      t.preventDefault(), setTimeout(function() {
        e.gl.isContextLost() && e.extensions.loseContext && e.extensions.loseContext.restoreContext();
      }, 0);
    }, i.prototype.handleContextRestored = function() {
      this.renderer.runners.contextChange.emit(this.gl);
    }, i.prototype.destroy = function() {
      var t = this.renderer.view;
      this.renderer = null, t.removeEventListener("webglcontextlost", this.handleContextLost), t.removeEventListener("webglcontextrestored", this.handleContextRestored), this.gl.useProgram(null), this.extensions.loseContext && this.extensions.loseContext.loseContext();
    }, i.prototype.postrender = function() {
      this.renderer.renderingToScreen && this.gl.flush();
    }, i.prototype.validateContext = function(t) {
      var e = t.getContextAttributes(), r = "WebGL2RenderingContext" in globalThis && t instanceof globalThis.WebGL2RenderingContext;
      r && (this.webGLVersion = 2), e && !e.stencil && console.warn("Provided WebGL context does not have a stencil buffer, masks may not render correctly");
      var n = r || !!t.getExtension("OES_element_index_uint");
      this.supports.uint32Indices = n, n || console.warn("Provided WebGL context does not support 32 index buffer, complex graphics may not render correctly");
    }, i;
  })()
), Dm = (
  /** @class */
  /* @__PURE__ */ (function() {
    function i(t) {
      this.framebuffer = t, this.stencil = null, this.dirtyId = -1, this.dirtyFormat = -1, this.dirtySize = -1, this.multisample = St.NONE, this.msaaBuffer = null, this.blitFramebuffer = null, this.mipLevel = 0;
    }
    return i;
  })()
), Fm = new vt(), Lm = (
  /** @class */
  (function() {
    function i(t) {
      this.renderer = t, this.managedFramebuffers = [], this.unknownFramebuffer = new Ca(10, 10), this.msaaSamples = null;
    }
    return i.prototype.contextChange = function() {
      this.disposeAll(!0);
      var t = this.gl = this.renderer.gl;
      if (this.CONTEXT_UID = this.renderer.CONTEXT_UID, this.current = this.unknownFramebuffer, this.viewport = new vt(), this.hasMRT = !0, this.writeDepthTexture = !0, this.renderer.context.webGLVersion === 1) {
        var e = this.renderer.context.extensions.drawBuffers, r = this.renderer.context.extensions.depthTexture;
        it.PREFER_ENV === je.WEBGL_LEGACY && (e = null, r = null), e ? t.drawBuffers = function(n) {
          return e.drawBuffersWEBGL(n);
        } : (this.hasMRT = !1, t.drawBuffers = function() {
        }), r || (this.writeDepthTexture = !1);
      } else
        this.msaaSamples = t.getInternalformatParameter(t.RENDERBUFFER, t.RGBA8, t.SAMPLES);
    }, i.prototype.bind = function(t, e, r) {
      r === void 0 && (r = 0);
      var n = this.gl;
      if (t) {
        var s = t.glFramebuffers[this.CONTEXT_UID] || this.initFramebuffer(t);
        this.current !== t && (this.current = t, n.bindFramebuffer(n.FRAMEBUFFER, s.framebuffer)), s.mipLevel !== r && (t.dirtyId++, t.dirtyFormat++, s.mipLevel = r), s.dirtyId !== t.dirtyId && (s.dirtyId = t.dirtyId, s.dirtyFormat !== t.dirtyFormat ? (s.dirtyFormat = t.dirtyFormat, s.dirtySize = t.dirtySize, this.updateFramebuffer(t, r)) : s.dirtySize !== t.dirtySize && (s.dirtySize = t.dirtySize, this.resizeFramebuffer(t)));
        for (var a = 0; a < t.colorTextures.length; a++) {
          var o = t.colorTextures[a];
          this.renderer.texture.unbind(o.parentTextureArray || o);
        }
        if (t.depthTexture && this.renderer.texture.unbind(t.depthTexture), e) {
          var h = e.width >> r, l = e.height >> r, u = h / e.width;
          this.setViewport(e.x * u, e.y * u, h, l);
        } else {
          var h = t.width >> r, l = t.height >> r;
          this.setViewport(0, 0, h, l);
        }
      } else
        this.current && (this.current = null, n.bindFramebuffer(n.FRAMEBUFFER, null)), e ? this.setViewport(e.x, e.y, e.width, e.height) : this.setViewport(0, 0, this.renderer.width, this.renderer.height);
    }, i.prototype.setViewport = function(t, e, r, n) {
      var s = this.viewport;
      t = Math.round(t), e = Math.round(e), r = Math.round(r), n = Math.round(n), (s.width !== r || s.height !== n || s.x !== t || s.y !== e) && (s.x = t, s.y = e, s.width = r, s.height = n, this.gl.viewport(t, e, r, n));
    }, Object.defineProperty(i.prototype, "size", {
      /**
       * Get the size of the current width and height. Returns object with `width` and `height` values.
       * @readonly
       */
      get: function() {
        return this.current ? { x: 0, y: 0, width: this.current.width, height: this.current.height } : { x: 0, y: 0, width: this.renderer.width, height: this.renderer.height };
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.clear = function(t, e, r, n, s) {
      s === void 0 && (s = gn.COLOR | gn.DEPTH);
      var a = this.gl;
      a.clearColor(t, e, r, n), a.clear(s);
    }, i.prototype.initFramebuffer = function(t) {
      var e = this.gl, r = new Dm(e.createFramebuffer());
      return r.multisample = this.detectSamples(t.multisample), t.glFramebuffers[this.CONTEXT_UID] = r, this.managedFramebuffers.push(t), t.disposeRunner.add(this), r;
    }, i.prototype.resizeFramebuffer = function(t) {
      var e = this.gl, r = t.glFramebuffers[this.CONTEXT_UID];
      r.msaaBuffer && (e.bindRenderbuffer(e.RENDERBUFFER, r.msaaBuffer), e.renderbufferStorageMultisample(e.RENDERBUFFER, r.multisample, e.RGBA8, t.width, t.height)), r.stencil && (e.bindRenderbuffer(e.RENDERBUFFER, r.stencil), r.msaaBuffer ? e.renderbufferStorageMultisample(e.RENDERBUFFER, r.multisample, e.DEPTH24_STENCIL8, t.width, t.height) : e.renderbufferStorage(e.RENDERBUFFER, e.DEPTH_STENCIL, t.width, t.height));
      var n = t.colorTextures, s = n.length;
      e.drawBuffers || (s = Math.min(s, 1));
      for (var a = 0; a < s; a++) {
        var o = n[a], h = o.parentTextureArray || o;
        this.renderer.texture.bind(h, 0);
      }
      t.depthTexture && this.writeDepthTexture && this.renderer.texture.bind(t.depthTexture, 0);
    }, i.prototype.updateFramebuffer = function(t, e) {
      var r = this.gl, n = t.glFramebuffers[this.CONTEXT_UID], s = t.colorTextures, a = s.length;
      r.drawBuffers || (a = Math.min(a, 1)), n.multisample > 1 && this.canMultisampleFramebuffer(t) ? (n.msaaBuffer = n.msaaBuffer || r.createRenderbuffer(), r.bindRenderbuffer(r.RENDERBUFFER, n.msaaBuffer), r.renderbufferStorageMultisample(r.RENDERBUFFER, n.multisample, r.RGBA8, t.width, t.height), r.framebufferRenderbuffer(r.FRAMEBUFFER, r.COLOR_ATTACHMENT0, r.RENDERBUFFER, n.msaaBuffer)) : n.msaaBuffer && (r.deleteRenderbuffer(n.msaaBuffer), n.msaaBuffer = null, n.blitFramebuffer && (n.blitFramebuffer.dispose(), n.blitFramebuffer = null));
      for (var o = [], h = 0; h < a; h++) {
        var l = s[h], u = l.parentTextureArray || l;
        this.renderer.texture.bind(u, 0), !(h === 0 && n.msaaBuffer) && (r.framebufferTexture2D(r.FRAMEBUFFER, r.COLOR_ATTACHMENT0 + h, l.target, u._glTextures[this.CONTEXT_UID].texture, e), o.push(r.COLOR_ATTACHMENT0 + h));
      }
      if (o.length > 1 && r.drawBuffers(o), t.depthTexture) {
        var c = this.writeDepthTexture;
        if (c) {
          var f = t.depthTexture;
          this.renderer.texture.bind(f, 0), r.framebufferTexture2D(r.FRAMEBUFFER, r.DEPTH_ATTACHMENT, r.TEXTURE_2D, f._glTextures[this.CONTEXT_UID].texture, e);
        }
      }
      (t.stencil || t.depth) && !(t.depthTexture && this.writeDepthTexture) ? (n.stencil = n.stencil || r.createRenderbuffer(), r.bindRenderbuffer(r.RENDERBUFFER, n.stencil), n.msaaBuffer ? r.renderbufferStorageMultisample(r.RENDERBUFFER, n.multisample, r.DEPTH24_STENCIL8, t.width, t.height) : r.renderbufferStorage(r.RENDERBUFFER, r.DEPTH_STENCIL, t.width, t.height), r.framebufferRenderbuffer(r.FRAMEBUFFER, r.DEPTH_STENCIL_ATTACHMENT, r.RENDERBUFFER, n.stencil)) : n.stencil && (r.deleteRenderbuffer(n.stencil), n.stencil = null);
    }, i.prototype.canMultisampleFramebuffer = function(t) {
      return this.renderer.context.webGLVersion !== 1 && t.colorTextures.length <= 1 && !t.depthTexture;
    }, i.prototype.detectSamples = function(t) {
      var e = this.msaaSamples, r = St.NONE;
      if (t <= 1 || e === null)
        return r;
      for (var n = 0; n < e.length; n++)
        if (e[n] <= t) {
          r = e[n];
          break;
        }
      return r === 1 && (r = St.NONE), r;
    }, i.prototype.blit = function(t, e, r) {
      var n = this, s = n.current, a = n.renderer, o = n.gl, h = n.CONTEXT_UID;
      if (a.context.webGLVersion === 2 && s) {
        var l = s.glFramebuffers[h];
        if (l) {
          if (!t) {
            if (!l.msaaBuffer)
              return;
            var u = s.colorTextures[0];
            if (!u)
              return;
            l.blitFramebuffer || (l.blitFramebuffer = new Ca(s.width, s.height), l.blitFramebuffer.addColorTexture(0, u)), t = l.blitFramebuffer, t.colorTextures[0] !== u && (t.colorTextures[0] = u, t.dirtyId++, t.dirtyFormat++), (t.width !== s.width || t.height !== s.height) && (t.width = s.width, t.height = s.height, t.dirtyId++, t.dirtySize++);
          }
          e || (e = Fm, e.width = s.width, e.height = s.height), r || (r = e);
          var c = e.width === r.width && e.height === r.height;
          this.bind(t), o.bindFramebuffer(o.READ_FRAMEBUFFER, l.framebuffer), o.blitFramebuffer(e.left, e.top, e.right, e.bottom, r.left, r.top, r.right, r.bottom, o.COLOR_BUFFER_BIT, c ? o.NEAREST : o.LINEAR);
        }
      }
    }, i.prototype.disposeFramebuffer = function(t, e) {
      var r = t.glFramebuffers[this.CONTEXT_UID], n = this.gl;
      if (r) {
        delete t.glFramebuffers[this.CONTEXT_UID];
        var s = this.managedFramebuffers.indexOf(t);
        s >= 0 && this.managedFramebuffers.splice(s, 1), t.disposeRunner.remove(this), e || (n.deleteFramebuffer(r.framebuffer), r.msaaBuffer && n.deleteRenderbuffer(r.msaaBuffer), r.stencil && n.deleteRenderbuffer(r.stencil)), r.blitFramebuffer && r.blitFramebuffer.dispose();
      }
    }, i.prototype.disposeAll = function(t) {
      var e = this.managedFramebuffers;
      this.managedFramebuffers = [];
      for (var r = 0; r < e.length; r++)
        this.disposeFramebuffer(e[r], t);
    }, i.prototype.forceStencil = function() {
      var t = this.current;
      if (t) {
        var e = t.glFramebuffers[this.CONTEXT_UID];
        if (!(!e || e.stencil)) {
          t.stencil = !0;
          var r = t.width, n = t.height, s = this.gl, a = s.createRenderbuffer();
          s.bindRenderbuffer(s.RENDERBUFFER, a), e.msaaBuffer ? s.renderbufferStorageMultisample(s.RENDERBUFFER, e.multisample, s.DEPTH24_STENCIL8, r, n) : s.renderbufferStorage(s.RENDERBUFFER, s.DEPTH_STENCIL, r, n), e.stencil = a, s.framebufferRenderbuffer(s.FRAMEBUFFER, s.DEPTH_STENCIL_ATTACHMENT, s.RENDERBUFFER, a);
        }
      }
    }, i.prototype.reset = function() {
      this.current = this.unknownFramebuffer, this.viewport = new vt();
    }, i.prototype.destroy = function() {
      this.renderer = null;
    }, i;
  })()
), qs = { 5126: 4, 5123: 2, 5121: 1 }, Bm = (
  /** @class */
  (function() {
    function i(t) {
      this.renderer = t, this._activeGeometry = null, this._activeVao = null, this.hasVao = !0, this.hasInstance = !0, this.canUseUInt32ElementIndex = !1, this.managedGeometries = {};
    }
    return i.prototype.contextChange = function() {
      this.disposeAll(!0);
      var t = this.gl = this.renderer.gl, e = this.renderer.context;
      if (this.CONTEXT_UID = this.renderer.CONTEXT_UID, e.webGLVersion !== 2) {
        var r = this.renderer.context.extensions.vertexArrayObject;
        it.PREFER_ENV === je.WEBGL_LEGACY && (r = null), r ? (t.createVertexArray = function() {
          return r.createVertexArrayOES();
        }, t.bindVertexArray = function(s) {
          return r.bindVertexArrayOES(s);
        }, t.deleteVertexArray = function(s) {
          return r.deleteVertexArrayOES(s);
        }) : (this.hasVao = !1, t.createVertexArray = function() {
          return null;
        }, t.bindVertexArray = function() {
          return null;
        }, t.deleteVertexArray = function() {
          return null;
        });
      }
      if (e.webGLVersion !== 2) {
        var n = t.getExtension("ANGLE_instanced_arrays");
        n ? (t.vertexAttribDivisor = function(s, a) {
          return n.vertexAttribDivisorANGLE(s, a);
        }, t.drawElementsInstanced = function(s, a, o, h, l) {
          return n.drawElementsInstancedANGLE(s, a, o, h, l);
        }, t.drawArraysInstanced = function(s, a, o, h) {
          return n.drawArraysInstancedANGLE(s, a, o, h);
        }) : this.hasInstance = !1;
      }
      this.canUseUInt32ElementIndex = e.webGLVersion === 2 || !!e.extensions.uint32ElementIndex;
    }, i.prototype.bind = function(t, e) {
      e = e || this.renderer.shader.shader;
      var r = this.gl, n = t.glVertexArrayObjects[this.CONTEXT_UID], s = !1;
      n || (this.managedGeometries[t.id] = t, t.disposeRunner.add(this), t.glVertexArrayObjects[this.CONTEXT_UID] = n = {}, s = !0);
      var a = n[e.program.id] || this.initGeometryVao(t, e, s);
      this._activeGeometry = t, this._activeVao !== a && (this._activeVao = a, this.hasVao ? r.bindVertexArray(a) : this.activateVao(t, e.program)), this.updateBuffers();
    }, i.prototype.reset = function() {
      this.unbind();
    }, i.prototype.updateBuffers = function() {
      for (var t = this._activeGeometry, e = this.renderer.buffer, r = 0; r < t.buffers.length; r++) {
        var n = t.buffers[r];
        e.update(n);
      }
    }, i.prototype.checkCompatibility = function(t, e) {
      var r = t.attributes, n = e.attributeData;
      for (var s in n)
        if (!r[s])
          throw new Error('shader and geometry incompatible, geometry missing the "' + s + '" attribute');
    }, i.prototype.getSignature = function(t, e) {
      var r = t.attributes, n = e.attributeData, s = ["g", t.id];
      for (var a in r)
        n[a] && s.push(a, n[a].location);
      return s.join("-");
    }, i.prototype.initGeometryVao = function(t, e, r) {
      r === void 0 && (r = !0);
      var n = this.gl, s = this.CONTEXT_UID, a = this.renderer.buffer, o = e.program;
      o.glPrograms[s] || this.renderer.shader.generateProgram(e), this.checkCompatibility(t, o);
      var h = this.getSignature(t, o), l = t.glVertexArrayObjects[this.CONTEXT_UID], u = l[h];
      if (u)
        return l[o.id] = u, u;
      var c = t.buffers, f = t.attributes, p = {}, v = {};
      for (var m in c)
        p[m] = 0, v[m] = 0;
      for (var m in f)
        !f[m].size && o.attributeData[m] ? f[m].size = o.attributeData[m].size : f[m].size || console.warn("PIXI Geometry attribute '" + m + "' size cannot be determined (likely the bound shader does not have the attribute)"), p[f[m].buffer] += f[m].size * qs[f[m].type];
      for (var m in f) {
        var d = f[m], x = d.size;
        d.stride === void 0 && (p[d.buffer] === x * qs[d.type] ? d.stride = 0 : d.stride = p[d.buffer]), d.start === void 0 && (d.start = v[d.buffer], v[d.buffer] += x * qs[d.type]);
      }
      u = n.createVertexArray(), n.bindVertexArray(u);
      for (var S = 0; S < c.length; S++) {
        var C = c[S];
        a.bind(C), r && C._glBuffers[s].refCount++;
      }
      return this.activateVao(t, o), this._activeVao = u, l[o.id] = u, l[h] = u, u;
    }, i.prototype.disposeGeometry = function(t, e) {
      var r;
      if (this.managedGeometries[t.id]) {
        delete this.managedGeometries[t.id];
        var n = t.glVertexArrayObjects[this.CONTEXT_UID], s = this.gl, a = t.buffers, o = (r = this.renderer) === null || r === void 0 ? void 0 : r.buffer;
        if (t.disposeRunner.remove(this), !!n) {
          if (o)
            for (var h = 0; h < a.length; h++) {
              var l = a[h]._glBuffers[this.CONTEXT_UID];
              l && (l.refCount--, l.refCount === 0 && !e && o.dispose(a[h], e));
            }
          if (!e) {
            for (var u in n)
              if (u[0] === "g") {
                var c = n[u];
                this._activeVao === c && this.unbind(), s.deleteVertexArray(c);
              }
          }
          delete t.glVertexArrayObjects[this.CONTEXT_UID];
        }
      }
    }, i.prototype.disposeAll = function(t) {
      for (var e = Object.keys(this.managedGeometries), r = 0; r < e.length; r++)
        this.disposeGeometry(this.managedGeometries[e[r]], t);
    }, i.prototype.activateVao = function(t, e) {
      var r = this.gl, n = this.CONTEXT_UID, s = this.renderer.buffer, a = t.buffers, o = t.attributes;
      t.indexBuffer && s.bind(t.indexBuffer);
      var h = null;
      for (var l in o) {
        var u = o[l], c = a[u.buffer], f = c._glBuffers[n];
        if (e.attributeData[l]) {
          h !== f && (s.bind(c), h = f);
          var p = e.attributeData[l].location;
          if (r.enableVertexAttribArray(p), r.vertexAttribPointer(p, u.size, u.type || r.FLOAT, u.normalized, u.stride, u.start), u.instance)
            if (this.hasInstance)
              r.vertexAttribDivisor(p, 1);
            else
              throw new Error("geometry error, GPU Instancing is not supported on this device");
        }
      }
    }, i.prototype.draw = function(t, e, r, n) {
      var s = this.gl, a = this._activeGeometry;
      if (a.indexBuffer) {
        var o = a.indexBuffer.data.BYTES_PER_ELEMENT, h = o === 2 ? s.UNSIGNED_SHORT : s.UNSIGNED_INT;
        o === 2 || o === 4 && this.canUseUInt32ElementIndex ? a.instanced ? s.drawElementsInstanced(t, e || a.indexBuffer.data.length, h, (r || 0) * o, n || 1) : s.drawElements(t, e || a.indexBuffer.data.length, h, (r || 0) * o) : console.warn("unsupported index buffer type: uint32");
      } else a.instanced ? s.drawArraysInstanced(t, r, e || a.getSize(), n || 1) : s.drawArrays(t, r, e || a.getSize());
      return this;
    }, i.prototype.unbind = function() {
      this.gl.bindVertexArray(null), this._activeVao = null, this._activeGeometry = null;
    }, i.prototype.destroy = function() {
      this.renderer = null;
    }, i;
  })()
), Nm = (
  /** @class */
  (function() {
    function i(t) {
      t === void 0 && (t = null), this.type = Ft.NONE, this.autoDetect = !0, this.maskObject = t || null, this.pooled = !1, this.isMaskData = !0, this.resolution = null, this.multisample = it.FILTER_MULTISAMPLE, this.enabled = !0, this.colorMask = 15, this._filters = null, this._stencilCounter = 0, this._scissorCounter = 0, this._scissorRect = null, this._scissorRectLocal = null, this._colorMask = 15, this._target = null;
    }
    return Object.defineProperty(i.prototype, "filter", {
      /**
       * The sprite mask filter.
       * If set to `null`, the default sprite mask filter is used.
       * @default null
       */
      get: function() {
        return this._filters ? this._filters[0] : null;
      },
      set: function(t) {
        t ? this._filters ? this._filters[0] = t : this._filters = [t] : this._filters = null;
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.reset = function() {
      this.pooled && (this.maskObject = null, this.type = Ft.NONE, this.autoDetect = !0), this._target = null, this._scissorRectLocal = null;
    }, i.prototype.copyCountersOrReset = function(t) {
      t ? (this._stencilCounter = t._stencilCounter, this._scissorCounter = t._scissorCounter, this._scissorRect = t._scissorRect) : (this._stencilCounter = 0, this._scissorCounter = 0, this._scissorRect = null);
    }, i;
  })()
);
function ul(i, t, e) {
  var r = i.createShader(t);
  return i.shaderSource(r, e), i.compileShader(r), r;
}
function cl(i, t) {
  var e = i.getShaderSource(t).split(`
`).map(function(l, u) {
    return u + ": " + l;
  }), r = i.getShaderInfoLog(t), n = r.split(`
`), s = {}, a = n.map(function(l) {
    return parseFloat(l.replace(/^ERROR\: 0\:([\d]+)\:.*$/, "$1"));
  }).filter(function(l) {
    return l && !s[l] ? (s[l] = !0, !0) : !1;
  }), o = [""];
  a.forEach(function(l) {
    e[l - 1] = "%c" + e[l - 1] + "%c", o.push("background: #FF0000; color:#FFFFFF; font-size: 10px", "font-size: 10px");
  });
  var h = e.join(`
`);
  o[0] = h, console.error(r), console.groupCollapsed("click to view full shader code"), console.warn.apply(console, o), console.groupEnd();
}
function Um(i, t, e, r) {
  i.getProgramParameter(t, i.LINK_STATUS) || (i.getShaderParameter(e, i.COMPILE_STATUS) || cl(i, e), i.getShaderParameter(r, i.COMPILE_STATUS) || cl(i, r), console.error("PixiJS Error: Could not initialize shader."), i.getProgramInfoLog(t) !== "" && console.warn("PixiJS Warning: gl.getProgramInfoLog()", i.getProgramInfoLog(t)));
}
function $s(i) {
  for (var t = new Array(i), e = 0; e < t.length; e++)
    t[e] = !1;
  return t;
}
function ku(i, t) {
  switch (i) {
    case "float":
      return 0;
    case "vec2":
      return new Float32Array(2 * t);
    case "vec3":
      return new Float32Array(3 * t);
    case "vec4":
      return new Float32Array(4 * t);
    case "int":
    case "uint":
    case "sampler2D":
    case "sampler2DArray":
      return 0;
    case "ivec2":
      return new Int32Array(2 * t);
    case "ivec3":
      return new Int32Array(3 * t);
    case "ivec4":
      return new Int32Array(4 * t);
    case "uvec2":
      return new Uint32Array(2 * t);
    case "uvec3":
      return new Uint32Array(3 * t);
    case "uvec4":
      return new Uint32Array(4 * t);
    case "bool":
      return !1;
    case "bvec2":
      return $s(2 * t);
    case "bvec3":
      return $s(3 * t);
    case "bvec4":
      return $s(4 * t);
    case "mat2":
      return new Float32Array([
        1,
        0,
        0,
        1
      ]);
    case "mat3":
      return new Float32Array([
        1,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        1
      ]);
    case "mat4":
      return new Float32Array([
        1,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        1
      ]);
  }
  return null;
}
var Gu = {}, Qr = Gu;
function km() {
  if (Qr === Gu || Qr && Qr.isContextLost()) {
    var i = it.ADAPTER.createCanvas(), t = void 0;
    it.PREFER_ENV >= je.WEBGL2 && (t = i.getContext("webgl2", {})), t || (t = i.getContext("webgl", {}) || i.getContext("experimental-webgl", {}), t ? t.getExtension("WEBGL_draw_buffers") : t = null), Qr = t;
  }
  return Qr;
}
var ji;
function Gm() {
  if (!ji) {
    ji = te.MEDIUM;
    var i = km();
    if (i && i.getShaderPrecisionFormat) {
      var t = i.getShaderPrecisionFormat(i.FRAGMENT_SHADER, i.HIGH_FLOAT);
      ji = t.precision ? te.HIGH : te.MEDIUM;
    }
  }
  return ji;
}
function fl(i, t, e) {
  if (i.substring(0, 9) !== "precision") {
    var r = t;
    return t === te.HIGH && e !== te.HIGH && (r = te.MEDIUM), "precision " + r + ` float;
` + i;
  } else if (e !== te.HIGH && i.substring(0, 15) === "precision highp")
    return i.replace("precision highp", "precision mediump");
  return i;
}
var Xm = {
  float: 1,
  vec2: 2,
  vec3: 3,
  vec4: 4,
  int: 1,
  ivec2: 2,
  ivec3: 3,
  ivec4: 4,
  uint: 1,
  uvec2: 2,
  uvec3: 3,
  uvec4: 4,
  bool: 1,
  bvec2: 2,
  bvec3: 3,
  bvec4: 4,
  mat2: 4,
  mat3: 9,
  mat4: 16,
  sampler2D: 1
};
function Xu(i) {
  return Xm[i];
}
var zi = null, dl = {
  FLOAT: "float",
  FLOAT_VEC2: "vec2",
  FLOAT_VEC3: "vec3",
  FLOAT_VEC4: "vec4",
  INT: "int",
  INT_VEC2: "ivec2",
  INT_VEC3: "ivec3",
  INT_VEC4: "ivec4",
  UNSIGNED_INT: "uint",
  UNSIGNED_INT_VEC2: "uvec2",
  UNSIGNED_INT_VEC3: "uvec3",
  UNSIGNED_INT_VEC4: "uvec4",
  BOOL: "bool",
  BOOL_VEC2: "bvec2",
  BOOL_VEC3: "bvec3",
  BOOL_VEC4: "bvec4",
  FLOAT_MAT2: "mat2",
  FLOAT_MAT3: "mat3",
  FLOAT_MAT4: "mat4",
  SAMPLER_2D: "sampler2D",
  INT_SAMPLER_2D: "sampler2D",
  UNSIGNED_INT_SAMPLER_2D: "sampler2D",
  SAMPLER_CUBE: "samplerCube",
  INT_SAMPLER_CUBE: "samplerCube",
  UNSIGNED_INT_SAMPLER_CUBE: "samplerCube",
  SAMPLER_2D_ARRAY: "sampler2DArray",
  INT_SAMPLER_2D_ARRAY: "sampler2DArray",
  UNSIGNED_INT_SAMPLER_2D_ARRAY: "sampler2DArray"
};
function Vu(i, t) {
  if (!zi) {
    var e = Object.keys(dl);
    zi = {};
    for (var r = 0; r < e.length; ++r) {
      var n = e[r];
      zi[i[n]] = dl[n];
    }
  }
  return zi[t];
}
var Hr = [
  // a float cache layer
  {
    test: function(i) {
      return i.type === "float" && i.size === 1 && !i.isArray;
    },
    code: function(i) {
      return `
            if(uv["` + i + '"] !== ud["' + i + `"].value)
            {
                ud["` + i + '"].value = uv["' + i + `"]
                gl.uniform1f(ud["` + i + '"].location, uv["' + i + `"])
            }
            `;
    }
  },
  // handling samplers
  {
    test: function(i, t) {
      return (i.type === "sampler2D" || i.type === "samplerCube" || i.type === "sampler2DArray") && i.size === 1 && !i.isArray && (t == null || t.castToBaseTexture !== void 0);
    },
    code: function(i) {
      return `t = syncData.textureCount++;

            renderer.texture.bind(uv["` + i + `"], t);

            if(ud["` + i + `"].value !== t)
            {
                ud["` + i + `"].value = t;
                gl.uniform1i(ud["` + i + `"].location, t);
; // eslint-disable-line max-len
            }`;
    }
  },
  // uploading pixi matrix object to mat3
  {
    test: function(i, t) {
      return i.type === "mat3" && i.size === 1 && !i.isArray && t.a !== void 0;
    },
    code: function(i) {
      return `
            gl.uniformMatrix3fv(ud["` + i + '"].location, false, uv["' + i + `"].toArray(true));
            `;
    },
    codeUbo: function(i) {
      return `
                var ` + i + "_matrix = uv." + i + `.toArray(true);

                data[offset] = ` + i + `_matrix[0];
                data[offset+1] = ` + i + `_matrix[1];
                data[offset+2] = ` + i + `_matrix[2];
        
                data[offset + 4] = ` + i + `_matrix[3];
                data[offset + 5] = ` + i + `_matrix[4];
                data[offset + 6] = ` + i + `_matrix[5];
        
                data[offset + 8] = ` + i + `_matrix[6];
                data[offset + 9] = ` + i + `_matrix[7];
                data[offset + 10] = ` + i + `_matrix[8];
            `;
    }
  },
  // uploading a pixi point as a vec2 with caching layer
  {
    test: function(i, t) {
      return i.type === "vec2" && i.size === 1 && !i.isArray && t.x !== void 0;
    },
    code: function(i) {
      return `
                cv = ud["` + i + `"].value;
                v = uv["` + i + `"];

                if(cv[0] !== v.x || cv[1] !== v.y)
                {
                    cv[0] = v.x;
                    cv[1] = v.y;
                    gl.uniform2f(ud["` + i + `"].location, v.x, v.y);
                }`;
    },
    codeUbo: function(i) {
      return `
                v = uv.` + i + `;

                data[offset] = v.x;
                data[offset+1] = v.y;
            `;
    }
  },
  // caching layer for a vec2
  {
    test: function(i) {
      return i.type === "vec2" && i.size === 1 && !i.isArray;
    },
    code: function(i) {
      return `
                cv = ud["` + i + `"].value;
                v = uv["` + i + `"];

                if(cv[0] !== v[0] || cv[1] !== v[1])
                {
                    cv[0] = v[0];
                    cv[1] = v[1];
                    gl.uniform2f(ud["` + i + `"].location, v[0], v[1]);
                }
            `;
    }
  },
  // upload a pixi rectangle as a vec4 with caching layer
  {
    test: function(i, t) {
      return i.type === "vec4" && i.size === 1 && !i.isArray && t.width !== void 0;
    },
    code: function(i) {
      return `
                cv = ud["` + i + `"].value;
                v = uv["` + i + `"];

                if(cv[0] !== v.x || cv[1] !== v.y || cv[2] !== v.width || cv[3] !== v.height)
                {
                    cv[0] = v.x;
                    cv[1] = v.y;
                    cv[2] = v.width;
                    cv[3] = v.height;
                    gl.uniform4f(ud["` + i + `"].location, v.x, v.y, v.width, v.height)
                }`;
    },
    codeUbo: function(i) {
      return `
                    v = uv.` + i + `;

                    data[offset] = v.x;
                    data[offset+1] = v.y;
                    data[offset+2] = v.width;
                    data[offset+3] = v.height;
                `;
    }
  },
  // a caching layer for vec4 uploading
  {
    test: function(i) {
      return i.type === "vec4" && i.size === 1 && !i.isArray;
    },
    code: function(i) {
      return `
                cv = ud["` + i + `"].value;
                v = uv["` + i + `"];

                if(cv[0] !== v[0] || cv[1] !== v[1] || cv[2] !== v[2] || cv[3] !== v[3])
                {
                    cv[0] = v[0];
                    cv[1] = v[1];
                    cv[2] = v[2];
                    cv[3] = v[3];

                    gl.uniform4f(ud["` + i + `"].location, v[0], v[1], v[2], v[3])
                }`;
    }
  }
], Vm = {
  float: `
    if (cv !== v)
    {
        cu.value = v;
        gl.uniform1f(location, v);
    }`,
  vec2: `
    if (cv[0] !== v[0] || cv[1] !== v[1])
    {
        cv[0] = v[0];
        cv[1] = v[1];

        gl.uniform2f(location, v[0], v[1])
    }`,
  vec3: `
    if (cv[0] !== v[0] || cv[1] !== v[1] || cv[2] !== v[2])
    {
        cv[0] = v[0];
        cv[1] = v[1];
        cv[2] = v[2];

        gl.uniform3f(location, v[0], v[1], v[2])
    }`,
  vec4: `
    if (cv[0] !== v[0] || cv[1] !== v[1] || cv[2] !== v[2] || cv[3] !== v[3])
    {
        cv[0] = v[0];
        cv[1] = v[1];
        cv[2] = v[2];
        cv[3] = v[3];

        gl.uniform4f(location, v[0], v[1], v[2], v[3]);
    }`,
  int: `
    if (cv !== v)
    {
        cu.value = v;

        gl.uniform1i(location, v);
    }`,
  ivec2: `
    if (cv[0] !== v[0] || cv[1] !== v[1])
    {
        cv[0] = v[0];
        cv[1] = v[1];

        gl.uniform2i(location, v[0], v[1]);
    }`,
  ivec3: `
    if (cv[0] !== v[0] || cv[1] !== v[1] || cv[2] !== v[2])
    {
        cv[0] = v[0];
        cv[1] = v[1];
        cv[2] = v[2];

        gl.uniform3i(location, v[0], v[1], v[2]);
    }`,
  ivec4: `
    if (cv[0] !== v[0] || cv[1] !== v[1] || cv[2] !== v[2] || cv[3] !== v[3])
    {
        cv[0] = v[0];
        cv[1] = v[1];
        cv[2] = v[2];
        cv[3] = v[3];

        gl.uniform4i(location, v[0], v[1], v[2], v[3]);
    }`,
  uint: `
    if (cv !== v)
    {
        cu.value = v;

        gl.uniform1ui(location, v);
    }`,
  uvec2: `
    if (cv[0] !== v[0] || cv[1] !== v[1])
    {
        cv[0] = v[0];
        cv[1] = v[1];

        gl.uniform2ui(location, v[0], v[1]);
    }`,
  uvec3: `
    if (cv[0] !== v[0] || cv[1] !== v[1] || cv[2] !== v[2])
    {
        cv[0] = v[0];
        cv[1] = v[1];
        cv[2] = v[2];

        gl.uniform3ui(location, v[0], v[1], v[2]);
    }`,
  uvec4: `
    if (cv[0] !== v[0] || cv[1] !== v[1] || cv[2] !== v[2] || cv[3] !== v[3])
    {
        cv[0] = v[0];
        cv[1] = v[1];
        cv[2] = v[2];
        cv[3] = v[3];

        gl.uniform4ui(location, v[0], v[1], v[2], v[3]);
    }`,
  bool: `
    if (cv !== v)
    {
        cu.value = v;
        gl.uniform1i(location, v);
    }`,
  bvec2: `
    if (cv[0] != v[0] || cv[1] != v[1])
    {
        cv[0] = v[0];
        cv[1] = v[1];

        gl.uniform2i(location, v[0], v[1]);
    }`,
  bvec3: `
    if (cv[0] !== v[0] || cv[1] !== v[1] || cv[2] !== v[2])
    {
        cv[0] = v[0];
        cv[1] = v[1];
        cv[2] = v[2];

        gl.uniform3i(location, v[0], v[1], v[2]);
    }`,
  bvec4: `
    if (cv[0] !== v[0] || cv[1] !== v[1] || cv[2] !== v[2] || cv[3] !== v[3])
    {
        cv[0] = v[0];
        cv[1] = v[1];
        cv[2] = v[2];
        cv[3] = v[3];

        gl.uniform4i(location, v[0], v[1], v[2], v[3]);
    }`,
  mat2: "gl.uniformMatrix2fv(location, false, v)",
  mat3: "gl.uniformMatrix3fv(location, false, v)",
  mat4: "gl.uniformMatrix4fv(location, false, v)",
  sampler2D: `
    if (cv !== v)
    {
        cu.value = v;

        gl.uniform1i(location, v);
    }`,
  samplerCube: `
    if (cv !== v)
    {
        cu.value = v;

        gl.uniform1i(location, v);
    }`,
  sampler2DArray: `
    if (cv !== v)
    {
        cu.value = v;

        gl.uniform1i(location, v);
    }`
}, Hm = {
  float: "gl.uniform1fv(location, v)",
  vec2: "gl.uniform2fv(location, v)",
  vec3: "gl.uniform3fv(location, v)",
  vec4: "gl.uniform4fv(location, v)",
  mat4: "gl.uniformMatrix4fv(location, false, v)",
  mat3: "gl.uniformMatrix3fv(location, false, v)",
  mat2: "gl.uniformMatrix2fv(location, false, v)",
  int: "gl.uniform1iv(location, v)",
  ivec2: "gl.uniform2iv(location, v)",
  ivec3: "gl.uniform3iv(location, v)",
  ivec4: "gl.uniform4iv(location, v)",
  uint: "gl.uniform1uiv(location, v)",
  uvec2: "gl.uniform2uiv(location, v)",
  uvec3: "gl.uniform3uiv(location, v)",
  uvec4: "gl.uniform4uiv(location, v)",
  bool: "gl.uniform1iv(location, v)",
  bvec2: "gl.uniform2iv(location, v)",
  bvec3: "gl.uniform3iv(location, v)",
  bvec4: "gl.uniform4iv(location, v)",
  sampler2D: "gl.uniform1iv(location, v)",
  samplerCube: "gl.uniform1iv(location, v)",
  sampler2DArray: "gl.uniform1iv(location, v)"
};
function jm(i, t) {
  var e, r = [`
        var v = null;
        var cv = null;
        var cu = null;
        var t = 0;
        var gl = renderer.gl;
    `];
  for (var n in i.uniforms) {
    var s = t[n];
    if (!s) {
      !((e = i.uniforms[n]) === null || e === void 0) && e.group && (i.uniforms[n].ubo ? r.push(`
                        renderer.shader.syncUniformBufferGroup(uv.` + n + ", '" + n + `');
                    `) : r.push(`
                        renderer.shader.syncUniformGroup(uv.` + n + `, syncData);
                    `));
      continue;
    }
    for (var a = i.uniforms[n], o = !1, h = 0; h < Hr.length; h++)
      if (Hr[h].test(s, a)) {
        r.push(Hr[h].code(n, a)), o = !0;
        break;
      }
    if (!o) {
      var l = s.size === 1 && !s.isArray ? Vm : Hm, u = l[s.type].replace("location", 'ud["' + n + '"].location');
      r.push(`
            cu = ud["` + n + `"];
            cv = cu.value;
            v = uv["` + n + `"];
            ` + u + ";");
    }
  }
  return new Function("ud", "uv", "renderer", "syncData", r.join(`
`));
}
var zm = [
  "precision mediump float;",
  "void main(void){",
  "float test = 0.1;",
  "%forloop%",
  "gl_FragColor = vec4(0.0);",
  "}"
].join(`
`);
function Ym(i) {
  for (var t = "", e = 0; e < i; ++e)
    e > 0 && (t += `
else `), e < i - 1 && (t += "if(test == " + e + ".0){}");
  return t;
}
function Wm(i, t) {
  if (i === 0)
    throw new Error("Invalid value of `0` passed to `checkMaxIfStatementsInShader`");
  for (var e = t.createShader(t.FRAGMENT_SHADER); ; ) {
    var r = zm.replace(/%forloop%/gi, Ym(i));
    if (t.shaderSource(e, r), t.compileShader(e), !t.getShaderParameter(e, t.COMPILE_STATUS))
      i = i / 2 | 0;
    else
      break;
  }
  return i;
}
var ti;
function qm() {
  if (typeof ti == "boolean")
    return ti;
  try {
    var i = new Function("param1", "param2", "param3", "return param1[param2] === param3;");
    ti = i({ a: "b" }, "a", "b") === !0;
  } catch {
    ti = !1;
  }
  return ti;
}
var $m = `varying vec2 vTextureCoord;

uniform sampler2D uSampler;

void main(void){
   gl_FragColor *= texture2D(uSampler, vTextureCoord);
}`, Zm = `attribute vec2 aVertexPosition;
attribute vec2 aTextureCoord;

uniform mat3 projectionMatrix;

varying vec2 vTextureCoord;

void main(void){
   gl_Position = vec4((projectionMatrix * vec3(aVertexPosition, 1.0)).xy, 0.0, 1.0);
   vTextureCoord = aTextureCoord;
}
`, Km = 0, Yi = {}, Pi = (
  /** @class */
  (function() {
    function i(t, e, r) {
      r === void 0 && (r = "pixi-shader"), this.id = Km++, this.vertexSrc = t || i.defaultVertexSrc, this.fragmentSrc = e || i.defaultFragmentSrc, this.vertexSrc = this.vertexSrc.trim(), this.fragmentSrc = this.fragmentSrc.trim(), this.vertexSrc.substring(0, 8) !== "#version" && (r = r.replace(/\s+/g, "-"), Yi[r] ? (Yi[r]++, r += "-" + Yi[r]) : Yi[r] = 1, this.vertexSrc = "#define SHADER_NAME " + r + `
` + this.vertexSrc, this.fragmentSrc = "#define SHADER_NAME " + r + `
` + this.fragmentSrc, this.vertexSrc = fl(this.vertexSrc, it.PRECISION_VERTEX, te.HIGH), this.fragmentSrc = fl(this.fragmentSrc, it.PRECISION_FRAGMENT, Gm())), this.glPrograms = {}, this.syncUniforms = null;
    }
    return Object.defineProperty(i, "defaultVertexSrc", {
      /**
       * The default vertex shader source.
       * @constant
       */
      get: function() {
        return Zm;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i, "defaultFragmentSrc", {
      /**
       * The default fragment shader source.
       * @constant
       */
      get: function() {
        return $m;
      },
      enumerable: !1,
      configurable: !0
    }), i.from = function(t, e, r) {
      var n = t + e, s = il[n];
      return s || (il[n] = s = new i(t, e, r)), s;
    }, i;
  })()
), Je = (
  /** @class */
  (function() {
    function i(t, e) {
      this.uniformBindCount = 0, this.program = t, e ? e instanceof Sr ? this.uniformGroup = e : this.uniformGroup = new Sr(e) : this.uniformGroup = new Sr({}), this.disposeRunner = new Vt("disposeShader");
    }
    return i.prototype.checkUniformExists = function(t, e) {
      if (e.uniforms[t])
        return !0;
      for (var r in e.uniforms) {
        var n = e.uniforms[r];
        if (n.group && this.checkUniformExists(t, n))
          return !0;
      }
      return !1;
    }, i.prototype.destroy = function() {
      this.uniformGroup = null, this.disposeRunner.emit(this), this.disposeRunner.destroy();
    }, Object.defineProperty(i.prototype, "uniforms", {
      /**
       * Shader uniform values, shortcut for `uniformGroup.uniforms`.
       * @readonly
       */
      get: function() {
        return this.uniformGroup.uniforms;
      },
      enumerable: !1,
      configurable: !0
    }), i.from = function(t, e, r) {
      var n = Pi.from(t, e);
      return new i(n, r);
    }, i;
  })()
), Zs = 0, Ks = 1, Js = 2, Qs = 3, ta = 4, ea = 5, Mr = (
  /** @class */
  (function() {
    function i() {
      this.data = 0, this.blendMode = ht.NORMAL, this.polygonOffset = 0, this.blend = !0, this.depthMask = !0;
    }
    return Object.defineProperty(i.prototype, "blend", {
      /**
       * Activates blending of the computed fragment color values.
       * @default true
       */
      get: function() {
        return !!(this.data & 1 << Zs);
      },
      set: function(t) {
        !!(this.data & 1 << Zs) !== t && (this.data ^= 1 << Zs);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "offsets", {
      /**
       * Activates adding an offset to depth values of polygon's fragments
       * @default false
       */
      get: function() {
        return !!(this.data & 1 << Ks);
      },
      set: function(t) {
        !!(this.data & 1 << Ks) !== t && (this.data ^= 1 << Ks);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "culling", {
      /**
       * Activates culling of polygons.
       * @default false
       */
      get: function() {
        return !!(this.data & 1 << Js);
      },
      set: function(t) {
        !!(this.data & 1 << Js) !== t && (this.data ^= 1 << Js);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "depthTest", {
      /**
       * Activates depth comparisons and updates to the depth buffer.
       * @default false
       */
      get: function() {
        return !!(this.data & 1 << Qs);
      },
      set: function(t) {
        !!(this.data & 1 << Qs) !== t && (this.data ^= 1 << Qs);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "depthMask", {
      /**
       * Enables or disables writing to the depth buffer.
       * @default true
       */
      get: function() {
        return !!(this.data & 1 << ea);
      },
      set: function(t) {
        !!(this.data & 1 << ea) !== t && (this.data ^= 1 << ea);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "clockwiseFrontFace", {
      /**
       * Specifies whether or not front or back-facing polygons can be culled.
       * @default false
       */
      get: function() {
        return !!(this.data & 1 << ta);
      },
      set: function(t) {
        !!(this.data & 1 << ta) !== t && (this.data ^= 1 << ta);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "blendMode", {
      /**
       * The blend mode to be applied when this state is set. Apply a value of `PIXI.BLEND_MODES.NORMAL` to reset the blend mode.
       * Setting this mode to anything other than NO_BLEND will automatically switch blending on.
       * @default PIXI.BLEND_MODES.NORMAL
       */
      get: function() {
        return this._blendMode;
      },
      set: function(t) {
        this.blend = t !== ht.NONE, this._blendMode = t;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "polygonOffset", {
      /**
       * The polygon offset. Setting this property to anything other than 0 will automatically enable polygon offset fill.
       * @default 0
       */
      get: function() {
        return this._polygonOffset;
      },
      set: function(t) {
        this.offsets = !!t, this._polygonOffset = t;
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.toString = function() {
      return "[@pixi/core:State " + ("blendMode=" + this.blendMode + " ") + ("clockwiseFrontFace=" + this.clockwiseFrontFace + " ") + ("culling=" + this.culling + " ") + ("depthMask=" + this.depthMask + " ") + ("polygonOffset=" + this.polygonOffset) + "]";
    }, i.for2d = function() {
      var t = new i();
      return t.depthTest = !1, t.blend = !0, t;
    }, i;
  })()
), Jm = `varying vec2 vTextureCoord;

uniform sampler2D uSampler;

void main(void){
   gl_FragColor = texture2D(uSampler, vTextureCoord);
}
`, Qm = `attribute vec2 aVertexPosition;

uniform mat3 projectionMatrix;

varying vec2 vTextureCoord;

uniform vec4 inputSize;
uniform vec4 outputFrame;

vec4 filterVertexPosition( void )
{
    vec2 position = aVertexPosition * max(outputFrame.zw, vec2(0.)) + outputFrame.xy;

    return vec4((projectionMatrix * vec3(position, 1.0)).xy, 0.0, 1.0);
}

vec2 filterTextureCoord( void )
{
    return aVertexPosition * (outputFrame.zw * inputSize.zw);
}

void main(void)
{
    gl_Position = filterVertexPosition();
    vTextureCoord = filterTextureCoord();
}
`, nr = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e, r, n) {
      var s = this, a = Pi.from(e || t.defaultVertexSrc, r || t.defaultFragmentSrc);
      return s = i.call(this, a, n) || this, s.padding = 0, s.resolution = it.FILTER_RESOLUTION, s.multisample = it.FILTER_MULTISAMPLE, s.enabled = !0, s.autoFit = !0, s.state = new Mr(), s;
    }
    return t.prototype.apply = function(e, r, n, s, a) {
      e.applyFilter(this, r, n, s);
    }, Object.defineProperty(t.prototype, "blendMode", {
      /**
       * Sets the blend mode of the filter.
       * @default PIXI.BLEND_MODES.NORMAL
       */
      get: function() {
        return this.state.blendMode;
      },
      set: function(e) {
        this.state.blendMode = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "resolution", {
      /**
       * The resolution of the filter. Setting this to be lower will lower the quality but
       * increase the performance of the filter.
       */
      get: function() {
        return this._resolution;
      },
      set: function(e) {
        this._resolution = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t, "defaultVertexSrc", {
      /**
       * The default vertex shader source
       * @constant
       */
      get: function() {
        return Qm;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t, "defaultFragmentSrc", {
      /**
       * The default fragment shader source
       * @constant
       */
      get: function() {
        return Jm;
      },
      enumerable: !1,
      configurable: !0
    }), t;
  })(Je)
), tg = `attribute vec2 aVertexPosition;
attribute vec2 aTextureCoord;

uniform mat3 projectionMatrix;
uniform mat3 otherMatrix;

varying vec2 vMaskCoord;
varying vec2 vTextureCoord;

void main(void)
{
    gl_Position = vec4((projectionMatrix * vec3(aVertexPosition, 1.0)).xy, 0.0, 1.0);

    vTextureCoord = aTextureCoord;
    vMaskCoord = ( otherMatrix * vec3( aTextureCoord, 1.0)  ).xy;
}
`, eg = `varying vec2 vMaskCoord;
varying vec2 vTextureCoord;

uniform sampler2D uSampler;
uniform sampler2D mask;
uniform float alpha;
uniform float npmAlpha;
uniform vec4 maskClamp;

void main(void)
{
    float clip = step(3.5,
        step(maskClamp.x, vMaskCoord.x) +
        step(maskClamp.y, vMaskCoord.y) +
        step(vMaskCoord.x, maskClamp.z) +
        step(vMaskCoord.y, maskClamp.w));

    vec4 original = texture2D(uSampler, vTextureCoord);
    vec4 masky = texture2D(mask, vMaskCoord);
    float alphaMul = 1.0 - npmAlpha * (1.0 - masky.a);

    original *= (alphaMul * masky.r * alpha * clip);

    gl_FragColor = original;
}
`, pl = new At(), po = (
  /** @class */
  (function() {
    function i(t, e) {
      this._texture = t, this.mapCoord = new At(), this.uClampFrame = new Float32Array(4), this.uClampOffset = new Float32Array(2), this._textureID = -1, this._updateID = 0, this.clampOffset = 0, this.clampMargin = typeof e > "u" ? 0.5 : e, this.isSimple = !1;
    }
    return Object.defineProperty(i.prototype, "texture", {
      /** Texture property. */
      get: function() {
        return this._texture;
      },
      set: function(t) {
        this._texture = t, this._textureID = -1;
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.multiplyUvs = function(t, e) {
      e === void 0 && (e = t);
      for (var r = this.mapCoord, n = 0; n < t.length; n += 2) {
        var s = t[n], a = t[n + 1];
        e[n] = s * r.a + a * r.c + r.tx, e[n + 1] = s * r.b + a * r.d + r.ty;
      }
      return e;
    }, i.prototype.update = function(t) {
      var e = this._texture;
      if (!e || !e.valid || !t && this._textureID === e._updateID)
        return !1;
      this._textureID = e._updateID, this._updateID++;
      var r = e._uvs;
      this.mapCoord.set(r.x1 - r.x0, r.y1 - r.y0, r.x3 - r.x0, r.y3 - r.y0, r.x0, r.y0);
      var n = e.orig, s = e.trim;
      s && (pl.set(n.width / s.width, 0, 0, n.height / s.height, -s.x / s.width, -s.y / s.height), this.mapCoord.append(pl));
      var a = e.baseTexture, o = this.uClampFrame, h = this.clampMargin / a.resolution, l = this.clampOffset;
      return o[0] = (e._frame.x + h + l) / a.width, o[1] = (e._frame.y + h + l) / a.height, o[2] = (e._frame.x + e._frame.width - h + l) / a.width, o[3] = (e._frame.y + e._frame.height - h + l) / a.height, this.uClampOffset[0] = l / a.realWidth, this.uClampOffset[1] = l / a.realHeight, this.isSimple = e._frame.width === a.width && e._frame.height === a.height && e.rotate === 0, !0;
    }, i;
  })()
), rg = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e, r, n) {
      var s = this, a = null;
      return typeof e != "string" && r === void 0 && n === void 0 && (a = e, e = void 0, r = void 0, n = void 0), s = i.call(this, e || tg, r || eg, n) || this, s.maskSprite = a, s.maskMatrix = new At(), s;
    }
    return Object.defineProperty(t.prototype, "maskSprite", {
      /**
       * Sprite mask
       * @type {PIXI.DisplayObject}
       */
      get: function() {
        return this._maskSprite;
      },
      set: function(e) {
        this._maskSprite = e, this._maskSprite && (this._maskSprite.renderable = !1);
      },
      enumerable: !1,
      configurable: !0
    }), t.prototype.apply = function(e, r, n, s) {
      var a = this._maskSprite, o = a._texture;
      o.valid && (o.uvMatrix || (o.uvMatrix = new po(o, 0)), o.uvMatrix.update(), this.uniforms.npmAlpha = o.baseTexture.alphaMode ? 0 : 1, this.uniforms.mask = o, this.uniforms.otherMatrix = e.calculateSpriteMatrix(this.maskMatrix, a).prepend(o.uvMatrix.mapCoord), this.uniforms.alpha = a.worldAlpha, this.uniforms.maskClamp = o.uvMatrix.uClampFrame, e.applyFilter(this, r, n, s));
    }, t;
  })(nr)
), ig = (
  /** @class */
  (function() {
    function i(t) {
      this.renderer = t, this.enableScissor = !0, this.alphaMaskPool = [], this.maskDataPool = [], this.maskStack = [], this.alphaMaskIndex = 0;
    }
    return i.prototype.setMaskStack = function(t) {
      this.maskStack = t, this.renderer.scissor.setMaskStack(t), this.renderer.stencil.setMaskStack(t);
    }, i.prototype.push = function(t, e) {
      var r = e;
      if (!r.isMaskData) {
        var n = this.maskDataPool.pop() || new Nm();
        n.pooled = !0, n.maskObject = e, r = n;
      }
      var s = this.maskStack.length !== 0 ? this.maskStack[this.maskStack.length - 1] : null;
      if (r.copyCountersOrReset(s), r._colorMask = s ? s._colorMask : 15, r.autoDetect && this.detect(r), r._target = t, r.type !== Ft.SPRITE && this.maskStack.push(r), r.enabled)
        switch (r.type) {
          case Ft.SCISSOR:
            this.renderer.scissor.push(r);
            break;
          case Ft.STENCIL:
            this.renderer.stencil.push(r);
            break;
          case Ft.SPRITE:
            r.copyCountersOrReset(null), this.pushSpriteMask(r);
            break;
          case Ft.COLOR:
            this.pushColorMask(r);
            break;
        }
      r.type === Ft.SPRITE && this.maskStack.push(r);
    }, i.prototype.pop = function(t) {
      var e = this.maskStack.pop();
      if (!(!e || e._target !== t)) {
        if (e.enabled)
          switch (e.type) {
            case Ft.SCISSOR:
              this.renderer.scissor.pop(e);
              break;
            case Ft.STENCIL:
              this.renderer.stencil.pop(e.maskObject);
              break;
            case Ft.SPRITE:
              this.popSpriteMask(e);
              break;
            case Ft.COLOR:
              this.popColorMask(e);
              break;
          }
        if (e.reset(), e.pooled && this.maskDataPool.push(e), this.maskStack.length !== 0) {
          var r = this.maskStack[this.maskStack.length - 1];
          r.type === Ft.SPRITE && r._filters && (r._filters[0].maskSprite = r.maskObject);
        }
      }
    }, i.prototype.detect = function(t) {
      var e = t.maskObject;
      e ? e.isSprite ? t.type = Ft.SPRITE : this.enableScissor && this.renderer.scissor.testScissor(t) ? t.type = Ft.SCISSOR : t.type = Ft.STENCIL : t.type = Ft.COLOR;
    }, i.prototype.pushSpriteMask = function(t) {
      var e, r, n = t.maskObject, s = t._target, a = t._filters;
      a || (a = this.alphaMaskPool[this.alphaMaskIndex], a || (a = this.alphaMaskPool[this.alphaMaskIndex] = [new rg()]));
      var o = this.renderer, h = o.renderTexture, l, u;
      if (h.current) {
        var c = h.current;
        l = t.resolution || c.resolution, u = (e = t.multisample) !== null && e !== void 0 ? e : c.multisample;
      } else
        l = t.resolution || o.resolution, u = (r = t.multisample) !== null && r !== void 0 ? r : o.multisample;
      a[0].resolution = l, a[0].multisample = u, a[0].maskSprite = n;
      var f = s.filterArea;
      s.filterArea = n.getBounds(!0), o.filter.push(s, a), s.filterArea = f, t._filters || this.alphaMaskIndex++;
    }, i.prototype.popSpriteMask = function(t) {
      this.renderer.filter.pop(), t._filters ? t._filters[0].maskSprite = null : (this.alphaMaskIndex--, this.alphaMaskPool[this.alphaMaskIndex][0].maskSprite = null);
    }, i.prototype.pushColorMask = function(t) {
      var e = t._colorMask, r = t._colorMask = e & t.colorMask;
      r !== e && this.renderer.gl.colorMask((r & 1) !== 0, (r & 2) !== 0, (r & 4) !== 0, (r & 8) !== 0);
    }, i.prototype.popColorMask = function(t) {
      var e = t._colorMask, r = this.maskStack.length > 0 ? this.maskStack[this.maskStack.length - 1]._colorMask : 15;
      r !== e && this.renderer.gl.colorMask((r & 1) !== 0, (r & 2) !== 0, (r & 4) !== 0, (r & 8) !== 0);
    }, i.prototype.destroy = function() {
      this.renderer = null;
    }, i;
  })()
), Hu = (
  /** @class */
  (function() {
    function i(t) {
      this.renderer = t, this.maskStack = [], this.glConst = 0;
    }
    return i.prototype.getStackLength = function() {
      return this.maskStack.length;
    }, i.prototype.setMaskStack = function(t) {
      var e = this.renderer.gl, r = this.getStackLength();
      this.maskStack = t;
      var n = this.getStackLength();
      n !== r && (n === 0 ? e.disable(this.glConst) : (e.enable(this.glConst), this._useCurrent()));
    }, i.prototype._useCurrent = function() {
    }, i.prototype.destroy = function() {
      this.renderer = null, this.maskStack = null;
    }, i;
  })()
), vl = new At(), ml = [], ng = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e) {
      var r = i.call(this, e) || this;
      return r.glConst = it.ADAPTER.getWebGLRenderingContext().SCISSOR_TEST, r;
    }
    return t.prototype.getStackLength = function() {
      var e = this.maskStack[this.maskStack.length - 1];
      return e ? e._scissorCounter : 0;
    }, t.prototype.calcScissorRect = function(e) {
      var r;
      if (!e._scissorRectLocal) {
        var n = e._scissorRect, s = e.maskObject, a = this.renderer, o = a.renderTexture, h = s.getBounds(!0, (r = ml.pop()) !== null && r !== void 0 ? r : new vt());
        this.roundFrameToPixels(h, o.current ? o.current.resolution : a.resolution, o.sourceFrame, o.destinationFrame, a.projection.transform), n && h.fit(n), e._scissorRectLocal = h;
      }
    }, t.isMatrixRotated = function(e) {
      if (!e)
        return !1;
      var r = e.a, n = e.b, s = e.c, a = e.d;
      return (Math.abs(n) > 1e-4 || Math.abs(s) > 1e-4) && (Math.abs(r) > 1e-4 || Math.abs(a) > 1e-4);
    }, t.prototype.testScissor = function(e) {
      var r = e.maskObject;
      if (!r.isFastRect || !r.isFastRect() || t.isMatrixRotated(r.worldTransform) || t.isMatrixRotated(this.renderer.projection.transform))
        return !1;
      this.calcScissorRect(e);
      var n = e._scissorRectLocal;
      return n.width > 0 && n.height > 0;
    }, t.prototype.roundFrameToPixels = function(e, r, n, s, a) {
      t.isMatrixRotated(a) || (a = a ? vl.copyFrom(a) : vl.identity(), a.translate(-n.x, -n.y).scale(s.width / n.width, s.height / n.height).translate(s.x, s.y), this.renderer.filter.transformAABB(a, e), e.fit(s), e.x = Math.round(e.x * r), e.y = Math.round(e.y * r), e.width = Math.round(e.width * r), e.height = Math.round(e.height * r));
    }, t.prototype.push = function(e) {
      e._scissorRectLocal || this.calcScissorRect(e);
      var r = this.renderer.gl;
      e._scissorRect || r.enable(r.SCISSOR_TEST), e._scissorCounter++, e._scissorRect = e._scissorRectLocal, this._useCurrent();
    }, t.prototype.pop = function(e) {
      var r = this.renderer.gl;
      e && ml.push(e._scissorRectLocal), this.getStackLength() > 0 ? this._useCurrent() : r.disable(r.SCISSOR_TEST);
    }, t.prototype._useCurrent = function() {
      var e = this.maskStack[this.maskStack.length - 1]._scissorRect, r;
      this.renderer.renderTexture.current ? r = e.y : r = this.renderer.height - e.height - e.y, this.renderer.gl.scissor(e.x, r, e.width, e.height);
    }, t;
  })(Hu)
), sg = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e) {
      var r = i.call(this, e) || this;
      return r.glConst = it.ADAPTER.getWebGLRenderingContext().STENCIL_TEST, r;
    }
    return t.prototype.getStackLength = function() {
      var e = this.maskStack[this.maskStack.length - 1];
      return e ? e._stencilCounter : 0;
    }, t.prototype.push = function(e) {
      var r = e.maskObject, n = this.renderer.gl, s = e._stencilCounter;
      s === 0 && (this.renderer.framebuffer.forceStencil(), n.clearStencil(0), n.clear(n.STENCIL_BUFFER_BIT), n.enable(n.STENCIL_TEST)), e._stencilCounter++;
      var a = e._colorMask;
      a !== 0 && (e._colorMask = 0, n.colorMask(!1, !1, !1, !1)), n.stencilFunc(n.EQUAL, s, 4294967295), n.stencilOp(n.KEEP, n.KEEP, n.INCR), r.renderable = !0, r.render(this.renderer), this.renderer.batch.flush(), r.renderable = !1, a !== 0 && (e._colorMask = a, n.colorMask((a & 1) !== 0, (a & 2) !== 0, (a & 4) !== 0, (a & 8) !== 0)), this._useCurrent();
    }, t.prototype.pop = function(e) {
      var r = this.renderer.gl;
      if (this.getStackLength() === 0)
        r.disable(r.STENCIL_TEST);
      else {
        var n = this.maskStack.length !== 0 ? this.maskStack[this.maskStack.length - 1] : null, s = n ? n._colorMask : 15;
        s !== 0 && (n._colorMask = 0, r.colorMask(!1, !1, !1, !1)), r.stencilOp(r.KEEP, r.KEEP, r.DECR), e.renderable = !0, e.render(this.renderer), this.renderer.batch.flush(), e.renderable = !1, s !== 0 && (n._colorMask = s, r.colorMask((s & 1) !== 0, (s & 2) !== 0, (s & 4) !== 0, (s & 8) !== 0)), this._useCurrent();
      }
    }, t.prototype._useCurrent = function() {
      var e = this.renderer.gl;
      e.stencilFunc(e.EQUAL, this.getStackLength(), 4294967295), e.stencilOp(e.KEEP, e.KEEP, e.KEEP);
    }, t;
  })(Hu)
), ag = (
  /** @class */
  (function() {
    function i(t) {
      this.renderer = t, this.destinationFrame = null, this.sourceFrame = null, this.defaultFrame = null, this.projectionMatrix = new At(), this.transform = null;
    }
    return i.prototype.update = function(t, e, r, n) {
      this.destinationFrame = t || this.destinationFrame || this.defaultFrame, this.sourceFrame = e || this.sourceFrame || t, this.calculateProjection(this.destinationFrame, this.sourceFrame, r, n), this.transform && this.projectionMatrix.append(this.transform);
      var s = this.renderer;
      s.globalUniforms.uniforms.projectionMatrix = this.projectionMatrix, s.globalUniforms.update(), s.shader.shader && s.shader.syncUniformGroup(s.shader.shader.uniforms.globals);
    }, i.prototype.calculateProjection = function(t, e, r, n) {
      var s = this.projectionMatrix, a = n ? -1 : 1;
      s.identity(), s.a = 1 / e.width * 2, s.d = a * (1 / e.height * 2), s.tx = -1 - e.x * s.a, s.ty = -a - e.y * s.d;
    }, i.prototype.setTransform = function(t) {
    }, i.prototype.destroy = function() {
      this.renderer = null;
    }, i;
  })()
), or = new vt(), ei = new vt(), og = (
  /** @class */
  (function() {
    function i(t) {
      this.renderer = t, this.clearColor = t._backgroundColorRgba, this.defaultMaskStack = [], this.current = null, this.sourceFrame = new vt(), this.destinationFrame = new vt(), this.viewportFrame = new vt();
    }
    return i.prototype.bind = function(t, e, r) {
      t === void 0 && (t = null);
      var n = this.renderer;
      this.current = t;
      var s, a, o;
      t ? (s = t.baseTexture, o = s.resolution, e || (or.width = t.frame.width, or.height = t.frame.height, e = or), r || (ei.x = t.frame.x, ei.y = t.frame.y, ei.width = e.width, ei.height = e.height, r = ei), a = s.framebuffer) : (o = n.resolution, e || (or.width = n.screen.width, or.height = n.screen.height, e = or), r || (r = or, r.width = e.width, r.height = e.height));
      var h = this.viewportFrame;
      h.x = r.x * o, h.y = r.y * o, h.width = r.width * o, h.height = r.height * o, t || (h.y = n.view.height - (h.y + h.height)), h.ceil(), this.renderer.framebuffer.bind(a, h), this.renderer.projection.update(r, e, o, !a), t ? this.renderer.mask.setMaskStack(s.maskStack) : this.renderer.mask.setMaskStack(this.defaultMaskStack), this.sourceFrame.copyFrom(e), this.destinationFrame.copyFrom(r);
    }, i.prototype.clear = function(t, e) {
      this.current ? t = t || this.current.baseTexture.clearColor : t = t || this.clearColor;
      var r = this.destinationFrame, n = this.current ? this.current.baseTexture : this.renderer.screen, s = r.width !== n.width || r.height !== n.height;
      if (s) {
        var a = this.viewportFrame, o = a.x, h = a.y, l = a.width, u = a.height;
        o = Math.round(o), h = Math.round(h), l = Math.round(l), u = Math.round(u), this.renderer.gl.enable(this.renderer.gl.SCISSOR_TEST), this.renderer.gl.scissor(o, h, l, u);
      }
      this.renderer.framebuffer.clear(t[0], t[1], t[2], t[3], e), s && this.renderer.scissor.pop();
    }, i.prototype.resize = function() {
      this.bind(null);
    }, i.prototype.reset = function() {
      this.bind(null);
    }, i.prototype.destroy = function() {
      this.renderer = null;
    }, i;
  })()
);
function hg(i, t, e, r, n) {
  e.buffer.update(n);
}
var lg = {
  float: `
        data[offset] = v;
    `,
  vec2: `
        data[offset] = v[0];
        data[offset+1] = v[1];
    `,
  vec3: `
        data[offset] = v[0];
        data[offset+1] = v[1];
        data[offset+2] = v[2];

    `,
  vec4: `
        data[offset] = v[0];
        data[offset+1] = v[1];
        data[offset+2] = v[2];
        data[offset+3] = v[3];
    `,
  mat2: `
        data[offset] = v[0];
        data[offset+1] = v[1];

        data[offset+4] = v[2];
        data[offset+5] = v[3];
    `,
  mat3: `
        data[offset] = v[0];
        data[offset+1] = v[1];
        data[offset+2] = v[2];

        data[offset + 4] = v[3];
        data[offset + 5] = v[4];
        data[offset + 6] = v[5];

        data[offset + 8] = v[6];
        data[offset + 9] = v[7];
        data[offset + 10] = v[8];
    `,
  mat4: `
        for(var i = 0; i < 16; i++)
        {
            data[offset + i] = v[i];
        }
    `
}, ju = {
  float: 4,
  vec2: 8,
  vec3: 12,
  vec4: 16,
  int: 4,
  ivec2: 8,
  ivec3: 12,
  ivec4: 16,
  uint: 4,
  uvec2: 8,
  uvec3: 12,
  uvec4: 16,
  bool: 4,
  bvec2: 8,
  bvec3: 12,
  bvec4: 16,
  mat2: 32,
  mat3: 48,
  mat4: 64
};
function ug(i) {
  for (var t = i.map(function(h) {
    return {
      data: h,
      offset: 0,
      dataLen: 0,
      dirty: 0
    };
  }), e = 0, r = 0, n = 0, s = 0; s < t.length; s++) {
    var a = t[s];
    if (e = ju[a.data.type], a.data.size > 1 && (e = Math.max(e, 16) * a.data.size), a.dataLen = e, r % e !== 0 && r < 16) {
      var o = r % e % 16;
      r += o, n += o;
    }
    r + e > 16 ? (n = Math.ceil(n / 16) * 16, a.offset = n, n += e, r = e) : (a.offset = n, r += e, n += e);
  }
  return n = Math.ceil(n / 16) * 16, { uboElements: t, size: n };
}
function cg(i, t) {
  var e = [];
  for (var r in i)
    t[r] && e.push(t[r]);
  return e.sort(function(n, s) {
    return n.index - s.index;
  }), e;
}
function fg(i, t) {
  if (!i.autoManage)
    return { size: 0, syncFunc: hg };
  for (var e = cg(i.uniforms, t), r = ug(e), n = r.uboElements, s = r.size, a = [`
    var v = null;
    var v2 = null;
    var cv = null;
    var t = 0;
    var gl = renderer.gl
    var index = 0;
    var data = buffer.data;
    `], o = 0; o < n.length; o++) {
    for (var h = n[o], l = i.uniforms[h.data.name], u = h.data.name, c = !1, f = 0; f < Hr.length; f++) {
      var p = Hr[f];
      if (p.codeUbo && p.test(h.data, l)) {
        a.push("offset = " + h.offset / 4 + ";", Hr[f].codeUbo(h.data.name, l)), c = !0;
        break;
      }
    }
    if (!c)
      if (h.data.size > 1) {
        var v = Xu(h.data.type), m = Math.max(ju[h.data.type] / 16, 1), d = v / m, x = (4 - d % 4) % 4;
        a.push(`
                cv = ud.` + u + `.value;
                v = uv.` + u + `;
                offset = ` + h.offset / 4 + `;

                t = 0;

                for(var i=0; i < ` + h.data.size * m + `; i++)
                {
                    for(var j = 0; j < ` + d + `; j++)
                    {
                        data[offset++] = v[t++];
                    }
                    offset += ` + x + `;
                }

                `);
      } else {
        var S = lg[h.data.type];
        a.push(`
                cv = ud.` + u + `.value;
                v = uv.` + u + `;
                offset = ` + h.offset / 4 + `;
                ` + S + `;
                `);
      }
  }
  return a.push(`
       renderer.buffer.update(buffer);
    `), {
    size: s,
    // eslint-disable-next-line no-new-func
    syncFunc: new Function("ud", "uv", "renderer", "syncData", "buffer", a.join(`
`))
  };
}
var dg = (
  /** @class */
  (function() {
    function i(t, e) {
      this.program = t, this.uniformData = e, this.uniformGroups = {}, this.uniformDirtyGroups = {}, this.uniformBufferBindings = {};
    }
    return i.prototype.destroy = function() {
      this.uniformData = null, this.uniformGroups = null, this.uniformDirtyGroups = null, this.uniformBufferBindings = null, this.program = null;
    }, i;
  })()
);
function pg(i, t) {
  for (var e = {}, r = t.getProgramParameter(i, t.ACTIVE_ATTRIBUTES), n = 0; n < r; n++) {
    var s = t.getActiveAttrib(i, n);
    if (s.name.indexOf("gl_") !== 0) {
      var a = Vu(t, s.type), o = {
        type: a,
        name: s.name,
        size: Xu(a),
        location: t.getAttribLocation(i, s.name)
      };
      e[s.name] = o;
    }
  }
  return e;
}
function vg(i, t) {
  for (var e = {}, r = t.getProgramParameter(i, t.ACTIVE_UNIFORMS), n = 0; n < r; n++) {
    var s = t.getActiveUniform(i, n), a = s.name.replace(/\[.*?\]$/, ""), o = !!s.name.match(/\[.*?\]$/), h = Vu(t, s.type);
    e[a] = {
      name: a,
      index: n,
      type: h,
      size: s.size,
      isArray: o,
      value: ku(h, s.size)
    };
  }
  return e;
}
function mg(i, t) {
  var e = ul(i, i.VERTEX_SHADER, t.vertexSrc), r = ul(i, i.FRAGMENT_SHADER, t.fragmentSrc), n = i.createProgram();
  if (i.attachShader(n, e), i.attachShader(n, r), i.linkProgram(n), i.getProgramParameter(n, i.LINK_STATUS) || Um(i, n, e, r), t.attributeData = pg(n, i), t.uniformData = vg(n, i), !/^[ \t]*#[ \t]*version[ \t]+300[ \t]+es[ \t]*$/m.test(t.vertexSrc)) {
    var s = Object.keys(t.attributeData);
    s.sort(function(u, c) {
      return u > c ? 1 : -1;
    });
    for (var a = 0; a < s.length; a++)
      t.attributeData[s[a]].location = a, i.bindAttribLocation(n, a, s[a]);
    i.linkProgram(n);
  }
  i.deleteShader(e), i.deleteShader(r);
  var o = {};
  for (var a in t.uniformData) {
    var h = t.uniformData[a];
    o[a] = {
      location: i.getUniformLocation(n, a),
      value: ku(h.type, h.size)
    };
  }
  var l = new dg(n, o);
  return l;
}
var gg = 0, Wi = { textureCount: 0, uboCount: 0 }, _g = (
  /** @class */
  (function() {
    function i(t) {
      this.destroyed = !1, this.renderer = t, this.systemCheck(), this.gl = null, this.shader = null, this.program = null, this.cache = {}, this._uboCache = {}, this.id = gg++;
    }
    return i.prototype.systemCheck = function() {
      if (!qm())
        throw new Error("Current environment does not allow unsafe-eval, please use @pixi/unsafe-eval module to enable support.");
    }, i.prototype.contextChange = function(t) {
      this.gl = t, this.reset();
    }, i.prototype.bind = function(t, e) {
      t.disposeRunner.add(this), t.uniforms.globals = this.renderer.globalUniforms;
      var r = t.program, n = r.glPrograms[this.renderer.CONTEXT_UID] || this.generateProgram(t);
      return this.shader = t, this.program !== r && (this.program = r, this.gl.useProgram(n.program)), e || (Wi.textureCount = 0, Wi.uboCount = 0, this.syncUniformGroup(t.uniformGroup, Wi)), n;
    }, i.prototype.setUniforms = function(t) {
      var e = this.shader.program, r = e.glPrograms[this.renderer.CONTEXT_UID];
      e.syncUniforms(r.uniformData, t, this.renderer);
    }, i.prototype.syncUniformGroup = function(t, e) {
      var r = this.getGlProgram();
      (!t.static || t.dirtyId !== r.uniformDirtyGroups[t.id]) && (r.uniformDirtyGroups[t.id] = t.dirtyId, this.syncUniforms(t, r, e));
    }, i.prototype.syncUniforms = function(t, e, r) {
      var n = t.syncUniforms[this.shader.program.id] || this.createSyncGroups(t);
      n(e.uniformData, t.uniforms, this.renderer, r);
    }, i.prototype.createSyncGroups = function(t) {
      var e = this.getSignature(t, this.shader.program.uniformData, "u");
      return this.cache[e] || (this.cache[e] = jm(t, this.shader.program.uniformData)), t.syncUniforms[this.shader.program.id] = this.cache[e], t.syncUniforms[this.shader.program.id];
    }, i.prototype.syncUniformBufferGroup = function(t, e) {
      var r = this.getGlProgram();
      if (!t.static || t.dirtyId !== 0 || !r.uniformGroups[t.id]) {
        t.dirtyId = 0;
        var n = r.uniformGroups[t.id] || this.createSyncBufferGroup(t, r, e);
        t.buffer.update(), n(r.uniformData, t.uniforms, this.renderer, Wi, t.buffer);
      }
      this.renderer.buffer.bindBufferBase(t.buffer, r.uniformBufferBindings[e]);
    }, i.prototype.createSyncBufferGroup = function(t, e, r) {
      var n = this.renderer.gl;
      this.renderer.buffer.bind(t.buffer);
      var s = this.gl.getUniformBlockIndex(e.program, r);
      e.uniformBufferBindings[r] = this.shader.uniformBindCount, n.uniformBlockBinding(e.program, s, this.shader.uniformBindCount), this.shader.uniformBindCount++;
      var a = this.getSignature(t, this.shader.program.uniformData, "ubo"), o = this._uboCache[a];
      if (o || (o = this._uboCache[a] = fg(t, this.shader.program.uniformData)), t.autoManage) {
        var h = new Float32Array(o.size / 4);
        t.buffer.update(h);
      }
      return e.uniformGroups[t.id] = o.syncFunc, e.uniformGroups[t.id];
    }, i.prototype.getSignature = function(t, e, r) {
      var n = t.uniforms, s = [r + "-"];
      for (var a in n)
        s.push(a), e[a] && s.push(e[a].type);
      return s.join("-");
    }, i.prototype.getGlProgram = function() {
      return this.shader ? this.shader.program.glPrograms[this.renderer.CONTEXT_UID] : null;
    }, i.prototype.generateProgram = function(t) {
      var e = this.gl, r = t.program, n = mg(e, r);
      return r.glPrograms[this.renderer.CONTEXT_UID] = n, n;
    }, i.prototype.reset = function() {
      this.program = null, this.shader = null;
    }, i.prototype.disposeShader = function(t) {
      this.shader === t && (this.shader = null);
    }, i.prototype.destroy = function() {
      this.renderer = null, this.destroyed = !0;
    }, i;
  })()
);
function yg(i, t) {
  return t === void 0 && (t = []), t[ht.NORMAL] = [i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.ADD] = [i.ONE, i.ONE], t[ht.MULTIPLY] = [i.DST_COLOR, i.ONE_MINUS_SRC_ALPHA, i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.SCREEN] = [i.ONE, i.ONE_MINUS_SRC_COLOR, i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.OVERLAY] = [i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.DARKEN] = [i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.LIGHTEN] = [i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.COLOR_DODGE] = [i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.COLOR_BURN] = [i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.HARD_LIGHT] = [i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.SOFT_LIGHT] = [i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.DIFFERENCE] = [i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.EXCLUSION] = [i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.HUE] = [i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.SATURATION] = [i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.COLOR] = [i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.LUMINOSITY] = [i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.NONE] = [0, 0], t[ht.NORMAL_NPM] = [i.SRC_ALPHA, i.ONE_MINUS_SRC_ALPHA, i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.ADD_NPM] = [i.SRC_ALPHA, i.ONE, i.ONE, i.ONE], t[ht.SCREEN_NPM] = [i.SRC_ALPHA, i.ONE_MINUS_SRC_COLOR, i.ONE, i.ONE_MINUS_SRC_ALPHA], t[ht.SRC_IN] = [i.DST_ALPHA, i.ZERO], t[ht.SRC_OUT] = [i.ONE_MINUS_DST_ALPHA, i.ZERO], t[ht.SRC_ATOP] = [i.DST_ALPHA, i.ONE_MINUS_SRC_ALPHA], t[ht.DST_OVER] = [i.ONE_MINUS_DST_ALPHA, i.ONE], t[ht.DST_IN] = [i.ZERO, i.SRC_ALPHA], t[ht.DST_OUT] = [i.ZERO, i.ONE_MINUS_SRC_ALPHA], t[ht.DST_ATOP] = [i.ONE_MINUS_DST_ALPHA, i.SRC_ALPHA], t[ht.XOR] = [i.ONE_MINUS_DST_ALPHA, i.ONE_MINUS_SRC_ALPHA], t[ht.SUBTRACT] = [i.ONE, i.ONE, i.ONE, i.ONE, i.FUNC_REVERSE_SUBTRACT, i.FUNC_ADD], t;
}
var xg = 0, bg = 1, Tg = 2, Eg = 3, Sg = 4, wg = 5, Pg = (
  /** @class */
  (function() {
    function i() {
      this.gl = null, this.stateId = 0, this.polygonOffset = 0, this.blendMode = ht.NONE, this._blendEq = !1, this.map = [], this.map[xg] = this.setBlend, this.map[bg] = this.setOffset, this.map[Tg] = this.setCullFace, this.map[Eg] = this.setDepthTest, this.map[Sg] = this.setFrontFace, this.map[wg] = this.setDepthMask, this.checks = [], this.defaultState = new Mr(), this.defaultState.blend = !0;
    }
    return i.prototype.contextChange = function(t) {
      this.gl = t, this.blendModes = yg(t), this.set(this.defaultState), this.reset();
    }, i.prototype.set = function(t) {
      if (t = t || this.defaultState, this.stateId !== t.data) {
        for (var e = this.stateId ^ t.data, r = 0; e; )
          e & 1 && this.map[r].call(this, !!(t.data & 1 << r)), e = e >> 1, r++;
        this.stateId = t.data;
      }
      for (var r = 0; r < this.checks.length; r++)
        this.checks[r](this, t);
    }, i.prototype.forceState = function(t) {
      t = t || this.defaultState;
      for (var e = 0; e < this.map.length; e++)
        this.map[e].call(this, !!(t.data & 1 << e));
      for (var e = 0; e < this.checks.length; e++)
        this.checks[e](this, t);
      this.stateId = t.data;
    }, i.prototype.setBlend = function(t) {
      this.updateCheck(i.checkBlendMode, t), this.gl[t ? "enable" : "disable"](this.gl.BLEND);
    }, i.prototype.setOffset = function(t) {
      this.updateCheck(i.checkPolygonOffset, t), this.gl[t ? "enable" : "disable"](this.gl.POLYGON_OFFSET_FILL);
    }, i.prototype.setDepthTest = function(t) {
      this.gl[t ? "enable" : "disable"](this.gl.DEPTH_TEST);
    }, i.prototype.setDepthMask = function(t) {
      this.gl.depthMask(t);
    }, i.prototype.setCullFace = function(t) {
      this.gl[t ? "enable" : "disable"](this.gl.CULL_FACE);
    }, i.prototype.setFrontFace = function(t) {
      this.gl.frontFace(this.gl[t ? "CW" : "CCW"]);
    }, i.prototype.setBlendMode = function(t) {
      if (t !== this.blendMode) {
        this.blendMode = t;
        var e = this.blendModes[t], r = this.gl;
        e.length === 2 ? r.blendFunc(e[0], e[1]) : r.blendFuncSeparate(e[0], e[1], e[2], e[3]), e.length === 6 ? (this._blendEq = !0, r.blendEquationSeparate(e[4], e[5])) : this._blendEq && (this._blendEq = !1, r.blendEquationSeparate(r.FUNC_ADD, r.FUNC_ADD));
      }
    }, i.prototype.setPolygonOffset = function(t, e) {
      this.gl.polygonOffset(t, e);
    }, i.prototype.reset = function() {
      this.gl.pixelStorei(this.gl.UNPACK_FLIP_Y_WEBGL, !1), this.forceState(this.defaultState), this._blendEq = !0, this.blendMode = -1, this.setBlendMode(0);
    }, i.prototype.updateCheck = function(t, e) {
      var r = this.checks.indexOf(t);
      e && r === -1 ? this.checks.push(t) : !e && r !== -1 && this.checks.splice(r, 1);
    }, i.checkBlendMode = function(t, e) {
      t.setBlendMode(e.blendMode);
    }, i.checkPolygonOffset = function(t, e) {
      t.setPolygonOffset(1, e.polygonOffset);
    }, i.prototype.destroy = function() {
      this.gl = null;
    }, i;
  })()
), Mg = (
  /** @class */
  (function() {
    function i(t) {
      this.renderer = t, this.count = 0, this.checkCount = 0, this.maxIdle = it.GC_MAX_IDLE, this.checkCountMax = it.GC_MAX_CHECK_COUNT, this.mode = it.GC_MODE;
    }
    return i.prototype.postrender = function() {
      this.renderer.renderingToScreen && (this.count++, this.mode !== yn.MANUAL && (this.checkCount++, this.checkCount > this.checkCountMax && (this.checkCount = 0, this.run())));
    }, i.prototype.run = function() {
      for (var t = this.renderer.texture, e = t.managedTextures, r = !1, n = 0; n < e.length; n++) {
        var s = e[n];
        !s.framebuffer && this.count - s.touched > this.maxIdle && (t.destroyTexture(s, !0), e[n] = null, r = !0);
      }
      if (r) {
        for (var a = 0, n = 0; n < e.length; n++)
          e[n] !== null && (e[a++] = e[n]);
        e.length = a;
      }
    }, i.prototype.unload = function(t) {
      var e = this.renderer.texture, r = t._texture;
      r && !r.framebuffer && e.destroyTexture(r);
      for (var n = t.children.length - 1; n >= 0; n--)
        this.unload(t.children[n]);
    }, i.prototype.destroy = function() {
      this.renderer = null;
    }, i;
  })()
);
function Cg(i) {
  var t, e, r, n, s, a, o, h, l, u, c, f, p, v, m, d, x, S, C, D, y, b, g;
  return "WebGL2RenderingContext" in globalThis && i instanceof globalThis.WebGL2RenderingContext ? g = (t = {}, t[ot.UNSIGNED_BYTE] = (e = {}, e[K.RGBA] = i.RGBA8, e[K.RGB] = i.RGB8, e[K.RG] = i.RG8, e[K.RED] = i.R8, e[K.RGBA_INTEGER] = i.RGBA8UI, e[K.RGB_INTEGER] = i.RGB8UI, e[K.RG_INTEGER] = i.RG8UI, e[K.RED_INTEGER] = i.R8UI, e[K.ALPHA] = i.ALPHA, e[K.LUMINANCE] = i.LUMINANCE, e[K.LUMINANCE_ALPHA] = i.LUMINANCE_ALPHA, e), t[ot.BYTE] = (r = {}, r[K.RGBA] = i.RGBA8_SNORM, r[K.RGB] = i.RGB8_SNORM, r[K.RG] = i.RG8_SNORM, r[K.RED] = i.R8_SNORM, r[K.RGBA_INTEGER] = i.RGBA8I, r[K.RGB_INTEGER] = i.RGB8I, r[K.RG_INTEGER] = i.RG8I, r[K.RED_INTEGER] = i.R8I, r), t[ot.UNSIGNED_SHORT] = (n = {}, n[K.RGBA_INTEGER] = i.RGBA16UI, n[K.RGB_INTEGER] = i.RGB16UI, n[K.RG_INTEGER] = i.RG16UI, n[K.RED_INTEGER] = i.R16UI, n[K.DEPTH_COMPONENT] = i.DEPTH_COMPONENT16, n), t[ot.SHORT] = (s = {}, s[K.RGBA_INTEGER] = i.RGBA16I, s[K.RGB_INTEGER] = i.RGB16I, s[K.RG_INTEGER] = i.RG16I, s[K.RED_INTEGER] = i.R16I, s), t[ot.UNSIGNED_INT] = (a = {}, a[K.RGBA_INTEGER] = i.RGBA32UI, a[K.RGB_INTEGER] = i.RGB32UI, a[K.RG_INTEGER] = i.RG32UI, a[K.RED_INTEGER] = i.R32UI, a[K.DEPTH_COMPONENT] = i.DEPTH_COMPONENT24, a), t[ot.INT] = (o = {}, o[K.RGBA_INTEGER] = i.RGBA32I, o[K.RGB_INTEGER] = i.RGB32I, o[K.RG_INTEGER] = i.RG32I, o[K.RED_INTEGER] = i.R32I, o), t[ot.FLOAT] = (h = {}, h[K.RGBA] = i.RGBA32F, h[K.RGB] = i.RGB32F, h[K.RG] = i.RG32F, h[K.RED] = i.R32F, h[K.DEPTH_COMPONENT] = i.DEPTH_COMPONENT32F, h), t[ot.HALF_FLOAT] = (l = {}, l[K.RGBA] = i.RGBA16F, l[K.RGB] = i.RGB16F, l[K.RG] = i.RG16F, l[K.RED] = i.R16F, l), t[ot.UNSIGNED_SHORT_5_6_5] = (u = {}, u[K.RGB] = i.RGB565, u), t[ot.UNSIGNED_SHORT_4_4_4_4] = (c = {}, c[K.RGBA] = i.RGBA4, c), t[ot.UNSIGNED_SHORT_5_5_5_1] = (f = {}, f[K.RGBA] = i.RGB5_A1, f), t[ot.UNSIGNED_INT_2_10_10_10_REV] = (p = {}, p[K.RGBA] = i.RGB10_A2, p[K.RGBA_INTEGER] = i.RGB10_A2UI, p), t[ot.UNSIGNED_INT_10F_11F_11F_REV] = (v = {}, v[K.RGB] = i.R11F_G11F_B10F, v), t[ot.UNSIGNED_INT_5_9_9_9_REV] = (m = {}, m[K.RGB] = i.RGB9_E5, m), t[ot.UNSIGNED_INT_24_8] = (d = {}, d[K.DEPTH_STENCIL] = i.DEPTH24_STENCIL8, d), t[ot.FLOAT_32_UNSIGNED_INT_24_8_REV] = (x = {}, x[K.DEPTH_STENCIL] = i.DEPTH32F_STENCIL8, x), t) : g = (S = {}, S[ot.UNSIGNED_BYTE] = (C = {}, C[K.RGBA] = i.RGBA, C[K.RGB] = i.RGB, C[K.ALPHA] = i.ALPHA, C[K.LUMINANCE] = i.LUMINANCE, C[K.LUMINANCE_ALPHA] = i.LUMINANCE_ALPHA, C), S[ot.UNSIGNED_SHORT_5_6_5] = (D = {}, D[K.RGB] = i.RGB, D), S[ot.UNSIGNED_SHORT_4_4_4_4] = (y = {}, y[K.RGBA] = i.RGBA, y), S[ot.UNSIGNED_SHORT_5_5_5_1] = (b = {}, b[K.RGBA] = i.RGBA, b), S), g;
}
var ra = (
  /** @class */
  /* @__PURE__ */ (function() {
    function i(t) {
      this.texture = t, this.width = -1, this.height = -1, this.dirtyId = -1, this.dirtyStyleId = -1, this.mipmap = !1, this.wrapMode = 33071, this.type = ot.UNSIGNED_BYTE, this.internalFormat = K.RGBA, this.samplerType = 0;
    }
    return i;
  })()
), Ag = (
  /** @class */
  (function() {
    function i(t) {
      this.renderer = t, this.boundTextures = [], this.currentLocation = -1, this.managedTextures = [], this._unknownBoundTextures = !1, this.unknownTexture = new pt(), this.hasIntegerTextures = !1;
    }
    return i.prototype.contextChange = function() {
      var t = this.gl = this.renderer.gl;
      this.CONTEXT_UID = this.renderer.CONTEXT_UID, this.webGLVersion = this.renderer.context.webGLVersion, this.internalFormats = Cg(t);
      var e = t.getParameter(t.MAX_TEXTURE_IMAGE_UNITS);
      this.boundTextures.length = e;
      for (var r = 0; r < e; r++)
        this.boundTextures[r] = null;
      this.emptyTextures = {};
      var n = new ra(t.createTexture());
      t.bindTexture(t.TEXTURE_2D, n.texture), t.texImage2D(t.TEXTURE_2D, 0, t.RGBA, 1, 1, 0, t.RGBA, t.UNSIGNED_BYTE, new Uint8Array(4)), this.emptyTextures[t.TEXTURE_2D] = n, this.emptyTextures[t.TEXTURE_CUBE_MAP] = new ra(t.createTexture()), t.bindTexture(t.TEXTURE_CUBE_MAP, this.emptyTextures[t.TEXTURE_CUBE_MAP].texture);
      for (var r = 0; r < 6; r++)
        t.texImage2D(t.TEXTURE_CUBE_MAP_POSITIVE_X + r, 0, t.RGBA, 1, 1, 0, t.RGBA, t.UNSIGNED_BYTE, null);
      t.texParameteri(t.TEXTURE_CUBE_MAP, t.TEXTURE_MAG_FILTER, t.LINEAR), t.texParameteri(t.TEXTURE_CUBE_MAP, t.TEXTURE_MIN_FILTER, t.LINEAR);
      for (var r = 0; r < this.boundTextures.length; r++)
        this.bind(null, r);
    }, i.prototype.bind = function(t, e) {
      e === void 0 && (e = 0);
      var r = this.gl;
      if (t = t == null ? void 0 : t.castToBaseTexture(), t && t.valid && !t.parentTextureArray) {
        t.touched = this.renderer.textureGC.count;
        var n = t._glTextures[this.CONTEXT_UID] || this.initTexture(t);
        this.boundTextures[e] !== t && (this.currentLocation !== e && (this.currentLocation = e, r.activeTexture(r.TEXTURE0 + e)), r.bindTexture(t.target, n.texture)), n.dirtyId !== t.dirtyId ? (this.currentLocation !== e && (this.currentLocation = e, r.activeTexture(r.TEXTURE0 + e)), this.updateTexture(t)) : n.dirtyStyleId !== t.dirtyStyleId && this.updateTextureStyle(t), this.boundTextures[e] = t;
      } else
        this.currentLocation !== e && (this.currentLocation = e, r.activeTexture(r.TEXTURE0 + e)), r.bindTexture(r.TEXTURE_2D, this.emptyTextures[r.TEXTURE_2D].texture), this.boundTextures[e] = null;
    }, i.prototype.reset = function() {
      this._unknownBoundTextures = !0, this.hasIntegerTextures = !1, this.currentLocation = -1;
      for (var t = 0; t < this.boundTextures.length; t++)
        this.boundTextures[t] = this.unknownTexture;
    }, i.prototype.unbind = function(t) {
      var e = this, r = e.gl, n = e.boundTextures;
      if (this._unknownBoundTextures) {
        this._unknownBoundTextures = !1;
        for (var s = 0; s < n.length; s++)
          n[s] === this.unknownTexture && this.bind(null, s);
      }
      for (var s = 0; s < n.length; s++)
        n[s] === t && (this.currentLocation !== s && (r.activeTexture(r.TEXTURE0 + s), this.currentLocation = s), r.bindTexture(t.target, this.emptyTextures[t.target].texture), n[s] = null);
    }, i.prototype.ensureSamplerType = function(t) {
      var e = this, r = e.boundTextures, n = e.hasIntegerTextures, s = e.CONTEXT_UID;
      if (n)
        for (var a = t - 1; a >= 0; --a) {
          var o = r[a];
          if (o) {
            var h = o._glTextures[s];
            h.samplerType !== _n.FLOAT && this.renderer.texture.unbind(o);
          }
        }
    }, i.prototype.initTexture = function(t) {
      var e = new ra(this.gl.createTexture());
      return e.dirtyId = -1, t._glTextures[this.CONTEXT_UID] = e, this.managedTextures.push(t), t.on("dispose", this.destroyTexture, this), e;
    }, i.prototype.initTextureType = function(t, e) {
      var r, n;
      e.internalFormat = (n = (r = this.internalFormats[t.type]) === null || r === void 0 ? void 0 : r[t.format]) !== null && n !== void 0 ? n : t.format, this.webGLVersion === 2 && t.type === ot.HALF_FLOAT ? e.type = this.gl.HALF_FLOAT : e.type = t.type;
    }, i.prototype.updateTexture = function(t) {
      var e = t._glTextures[this.CONTEXT_UID];
      if (e) {
        var r = this.renderer;
        if (this.initTextureType(t, e), t.resource && t.resource.upload(r, t, e))
          e.samplerType !== _n.FLOAT && (this.hasIntegerTextures = !0);
        else {
          var n = t.realWidth, s = t.realHeight, a = r.gl;
          (e.width !== n || e.height !== s || e.dirtyId < 0) && (e.width = n, e.height = s, a.texImage2D(t.target, 0, e.internalFormat, n, s, 0, t.format, e.type, null));
        }
        t.dirtyStyleId !== e.dirtyStyleId && this.updateTextureStyle(t), e.dirtyId = t.dirtyId;
      }
    }, i.prototype.destroyTexture = function(t, e) {
      var r = this.gl;
      if (t = t.castToBaseTexture(), t._glTextures[this.CONTEXT_UID] && (this.unbind(t), r.deleteTexture(t._glTextures[this.CONTEXT_UID].texture), t.off("dispose", this.destroyTexture, this), delete t._glTextures[this.CONTEXT_UID], !e)) {
        var n = this.managedTextures.indexOf(t);
        n !== -1 && Vr(this.managedTextures, n, 1);
      }
    }, i.prototype.updateTextureStyle = function(t) {
      var e = t._glTextures[this.CONTEXT_UID];
      e && ((t.mipmap === ee.POW2 || this.webGLVersion !== 2) && !t.isPowerOfTwo ? e.mipmap = !1 : e.mipmap = t.mipmap >= 1, this.webGLVersion !== 2 && !t.isPowerOfTwo ? e.wrapMode = Ie.CLAMP : e.wrapMode = t.wrapMode, t.resource && t.resource.style(this.renderer, t, e) || this.setStyle(t, e), e.dirtyStyleId = t.dirtyStyleId);
    }, i.prototype.setStyle = function(t, e) {
      var r = this.gl;
      if (e.mipmap && t.mipmap !== ee.ON_MANUAL && r.generateMipmap(t.target), r.texParameteri(t.target, r.TEXTURE_WRAP_S, e.wrapMode), r.texParameteri(t.target, r.TEXTURE_WRAP_T, e.wrapMode), e.mipmap) {
        r.texParameteri(t.target, r.TEXTURE_MIN_FILTER, t.scaleMode === ae.LINEAR ? r.LINEAR_MIPMAP_LINEAR : r.NEAREST_MIPMAP_NEAREST);
        var n = this.renderer.context.extensions.anisotropicFiltering;
        if (n && t.anisotropicLevel > 0 && t.scaleMode === ae.LINEAR) {
          var s = Math.min(t.anisotropicLevel, r.getParameter(n.MAX_TEXTURE_MAX_ANISOTROPY_EXT));
          r.texParameterf(t.target, n.TEXTURE_MAX_ANISOTROPY_EXT, s);
        }
      } else
        r.texParameteri(t.target, r.TEXTURE_MIN_FILTER, t.scaleMode === ae.LINEAR ? r.LINEAR : r.NEAREST);
      r.texParameteri(t.target, r.TEXTURE_MAG_FILTER, t.scaleMode === ae.LINEAR ? r.LINEAR : r.NEAREST);
    }, i.prototype.destroy = function() {
      this.renderer = null;
    }, i;
  })()
), ia = new At(), Ig = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e, r) {
      e === void 0 && (e = mi.UNKNOWN);
      var n = i.call(this) || this;
      return r = Object.assign({}, it.RENDER_OPTIONS, r), n.options = r, n.type = e, n.screen = new vt(0, 0, r.width, r.height), n.view = r.view || it.ADAPTER.createCanvas(), n.resolution = r.resolution || it.RESOLUTION, n.useContextAlpha = r.useContextAlpha, n.autoDensity = !!r.autoDensity, n.preserveDrawingBuffer = r.preserveDrawingBuffer, n.clearBeforeRender = r.clearBeforeRender, n._backgroundColor = 0, n._backgroundColorRgba = [0, 0, 0, 1], n._backgroundColorString = "#000000", n.backgroundColor = r.backgroundColor || n._backgroundColor, n.backgroundAlpha = r.backgroundAlpha, r.transparent !== void 0 && (me("6.0.0", "Option transparent is deprecated, please use backgroundAlpha instead."), n.useContextAlpha = r.transparent, n.backgroundAlpha = r.transparent ? 0 : 1), n._lastObjectRendered = null, n.plugins = {}, n;
    }
    return t.prototype.initPlugins = function(e) {
      for (var r in e)
        this.plugins[r] = new e[r](this);
    }, Object.defineProperty(t.prototype, "width", {
      /**
       * Same as view.width, actual number of pixels in the canvas by horizontal.
       * @member {number}
       * @readonly
       * @default 800
       */
      get: function() {
        return this.view.width;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "height", {
      /**
       * Same as view.height, actual number of pixels in the canvas by vertical.
       * @member {number}
       * @readonly
       * @default 600
       */
      get: function() {
        return this.view.height;
      },
      enumerable: !1,
      configurable: !0
    }), t.prototype.resize = function(e, r) {
      this.view.width = Math.round(e * this.resolution), this.view.height = Math.round(r * this.resolution);
      var n = this.view.width / this.resolution, s = this.view.height / this.resolution;
      this.screen.width = n, this.screen.height = s, this.autoDensity && (this.view.style.width = n + "px", this.view.style.height = s + "px"), this.emit("resize", n, s);
    }, t.prototype.generateTexture = function(e, r, n, s) {
      r === void 0 && (r = {}), typeof r == "number" && (me("6.1.0", "generateTexture options (scaleMode, resolution, region) are now object options."), r = { scaleMode: r, resolution: n, region: s });
      var a = r.region, o = fm(r, ["region"]);
      s = a || e.getLocalBounds(null, !0), s.width === 0 && (s.width = 1), s.height === 0 && (s.height = 1);
      var h = Pr.create(Ma({ width: s.width, height: s.height }, o));
      return ia.tx = -s.x, ia.ty = -s.y, this.render(e, {
        renderTexture: h,
        clear: !1,
        transform: ia,
        skipUpdateTransform: !!e.parent
      }), h;
    }, t.prototype.destroy = function(e) {
      for (var r in this.plugins)
        this.plugins[r].destroy(), this.plugins[r] = null;
      e && this.view.parentNode && this.view.parentNode.removeChild(this.view);
      var n = this;
      n.plugins = null, n.type = mi.UNKNOWN, n.view = null, n.screen = null, n._tempDisplayObjectParent = null, n.options = null, this._backgroundColorRgba = null, this._backgroundColorString = null, this._lastObjectRendered = null;
    }, Object.defineProperty(t.prototype, "backgroundColor", {
      /**
       * The background color to fill if not transparent
       * @member {number}
       */
      get: function() {
        return this._backgroundColor;
      },
      set: function(e) {
        this._backgroundColor = e, this._backgroundColorString = wu(e), Yr(e, this._backgroundColorRgba);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "backgroundAlpha", {
      /**
       * The background color alpha. Setting this to 0 will make the canvas transparent.
       * @member {number}
       */
      get: function() {
        return this._backgroundColorRgba[3];
      },
      set: function(e) {
        this._backgroundColorRgba[3] = e;
      },
      enumerable: !1,
      configurable: !0
    }), t;
  })(ir)
), Rg = (
  /** @class */
  /* @__PURE__ */ (function() {
    function i(t) {
      this.buffer = t || null, this.updateID = -1, this.byteLength = -1, this.refCount = 0;
    }
    return i;
  })()
), Og = (
  /** @class */
  (function() {
    function i(t) {
      this.renderer = t, this.managedBuffers = {}, this.boundBufferBases = {};
    }
    return i.prototype.destroy = function() {
      this.renderer = null;
    }, i.prototype.contextChange = function() {
      this.disposeAll(!0), this.gl = this.renderer.gl, this.CONTEXT_UID = this.renderer.CONTEXT_UID;
    }, i.prototype.bind = function(t) {
      var e = this, r = e.gl, n = e.CONTEXT_UID, s = t._glBuffers[n] || this.createGLBuffer(t);
      r.bindBuffer(t.type, s.buffer);
    }, i.prototype.bindBufferBase = function(t, e) {
      var r = this, n = r.gl, s = r.CONTEXT_UID;
      if (this.boundBufferBases[e] !== t) {
        var a = t._glBuffers[s] || this.createGLBuffer(t);
        this.boundBufferBases[e] = t, n.bindBufferBase(n.UNIFORM_BUFFER, e, a.buffer);
      }
    }, i.prototype.bindBufferRange = function(t, e, r) {
      var n = this, s = n.gl, a = n.CONTEXT_UID;
      r = r || 0;
      var o = t._glBuffers[a] || this.createGLBuffer(t);
      s.bindBufferRange(s.UNIFORM_BUFFER, e || 0, o.buffer, r * 256, 256);
    }, i.prototype.update = function(t) {
      var e = this, r = e.gl, n = e.CONTEXT_UID, s = t._glBuffers[n];
      if (t._updateID !== s.updateID)
        if (s.updateID = t._updateID, r.bindBuffer(t.type, s.buffer), s.byteLength >= t.data.byteLength)
          r.bufferSubData(t.type, 0, t.data);
        else {
          var a = t.static ? r.STATIC_DRAW : r.DYNAMIC_DRAW;
          s.byteLength = t.data.byteLength, r.bufferData(t.type, t.data, a);
        }
    }, i.prototype.dispose = function(t, e) {
      if (this.managedBuffers[t.id]) {
        delete this.managedBuffers[t.id];
        var r = t._glBuffers[this.CONTEXT_UID], n = this.gl;
        t.disposeRunner.remove(this), r && (e || n.deleteBuffer(r.buffer), delete t._glBuffers[this.CONTEXT_UID]);
      }
    }, i.prototype.disposeAll = function(t) {
      for (var e = Object.keys(this.managedBuffers), r = 0; r < e.length; r++)
        this.dispose(this.managedBuffers[e[r]], t);
    }, i.prototype.createGLBuffer = function(t) {
      var e = this, r = e.CONTEXT_UID, n = e.gl;
      return t._glBuffers[r] = new Rg(n.createBuffer()), this.managedBuffers[t.id] = t, t.disposeRunner.add(this), t._glBuffers[r];
    }, i;
  })()
), zu = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e) {
      var r = i.call(this, mi.WEBGL, e) || this;
      return e = r.options, r.gl = null, r.CONTEXT_UID = 0, r.runners = {
        destroy: new Vt("destroy"),
        contextChange: new Vt("contextChange"),
        reset: new Vt("reset"),
        update: new Vt("update"),
        postrender: new Vt("postrender"),
        prerender: new Vt("prerender"),
        resize: new Vt("resize")
      }, r.runners.contextChange.add(r), r.globalUniforms = new Sr({
        projectionMatrix: new At()
      }, !0), r.addSystem(ig, "mask").addSystem(Om, "context").addSystem(Pg, "state").addSystem(_g, "shader").addSystem(Ag, "texture").addSystem(Og, "buffer").addSystem(Bm, "geometry").addSystem(Lm, "framebuffer").addSystem(ng, "scissor").addSystem(sg, "stencil").addSystem(ag, "projection").addSystem(Mg, "textureGC").addSystem(Im, "filter").addSystem(og, "renderTexture").addSystem(Rm, "batch"), r.initPlugins(t.__plugins), r.multisample = void 0, e.context ? r.context.initFromContext(e.context) : r.context.initFromOptions({
        alpha: !!r.useContextAlpha,
        antialias: e.antialias,
        premultipliedAlpha: r.useContextAlpha && r.useContextAlpha !== "notMultiplied",
        stencil: !0,
        preserveDrawingBuffer: e.preserveDrawingBuffer,
        powerPreference: r.options.powerPreference
      }), r.renderingToScreen = !0, ld(r.context.webGLVersion === 2 ? "WebGL 2" : "WebGL 1"), r.resize(r.options.width, r.options.height), r;
    }
    return t.create = function(e) {
      if (ud())
        return new t(e);
      throw new Error('WebGL unsupported in this browser, use "pixi.js-legacy" for fallback canvas2d support.');
    }, t.prototype.contextChange = function() {
      var e = this.gl, r;
      if (this.context.webGLVersion === 1) {
        var n = e.getParameter(e.FRAMEBUFFER_BINDING);
        e.bindFramebuffer(e.FRAMEBUFFER, null), r = e.getParameter(e.SAMPLES), e.bindFramebuffer(e.FRAMEBUFFER, n);
      } else {
        var n = e.getParameter(e.DRAW_FRAMEBUFFER_BINDING);
        e.bindFramebuffer(e.DRAW_FRAMEBUFFER, null), r = e.getParameter(e.SAMPLES), e.bindFramebuffer(e.DRAW_FRAMEBUFFER, n);
      }
      r >= St.HIGH ? this.multisample = St.HIGH : r >= St.MEDIUM ? this.multisample = St.MEDIUM : r >= St.LOW ? this.multisample = St.LOW : this.multisample = St.NONE;
    }, t.prototype.addSystem = function(e, r) {
      var n = new e(this);
      if (this[r])
        throw new Error('Whoops! The name "' + r + '" is already in use');
      this[r] = n;
      for (var s in this.runners)
        this.runners[s].add(n);
      return this;
    }, t.prototype.render = function(e, r) {
      var n, s, a, o;
      if (r && (r instanceof Pr ? (me("6.0.0", "Renderer#render arguments changed, use options instead."), n = r, s = arguments[2], a = arguments[3], o = arguments[4]) : (n = r.renderTexture, s = r.clear, a = r.transform, o = r.skipUpdateTransform)), this.renderingToScreen = !n, this.runners.prerender.emit(), this.emit("prerender"), this.projection.transform = a, !this.context.isLost) {
        if (n || (this._lastObjectRendered = e), !o) {
          var h = e.enableTempParent();
          e.updateTransform(), e.disableTempParent(h);
        }
        this.renderTexture.bind(n), this.batch.currentRenderer.start(), (s !== void 0 ? s : this.clearBeforeRender) && this.renderTexture.clear(), e.render(this), this.batch.currentRenderer.flush(), n && n.baseTexture.update(), this.runners.postrender.emit(), this.projection.transform = null, this.emit("postrender");
      }
    }, t.prototype.generateTexture = function(e, r, n, s) {
      r === void 0 && (r = {});
      var a = i.prototype.generateTexture.call(this, e, r, n, s);
      return this.framebuffer.blit(), a;
    }, t.prototype.resize = function(e, r) {
      i.prototype.resize.call(this, e, r), this.runners.resize.emit(this.screen.height, this.screen.width);
    }, t.prototype.reset = function() {
      return this.runners.reset.emit(), this;
    }, t.prototype.clear = function() {
      this.renderTexture.bind(), this.renderTexture.clear();
    }, t.prototype.destroy = function(e) {
      this.runners.destroy.emit();
      for (var r in this.runners)
        this.runners[r].destroy();
      i.prototype.destroy.call(this, e), this.gl = null;
    }, Object.defineProperty(t.prototype, "extract", {
      /**
       * Please use `plugins.extract` instead.
       * @member {PIXI.Extract} extract
       * @deprecated since 6.0.0
       * @readonly
       */
      get: function() {
        return me("6.0.0", "Renderer#extract has been deprecated, please use Renderer#plugins.extract instead."), this.plugins.extract;
      },
      enumerable: !1,
      configurable: !0
    }), t.registerPlugin = function(e, r) {
      me("6.5.0", "Renderer.registerPlugin() has been deprecated, please use extensions.add() instead."), Ye.add({
        name: e,
        type: _t.RendererPlugin,
        ref: r
      });
    }, t.__plugins = {}, t;
  })(Ig)
);
Ye.handleByMap(_t.RendererPlugin, zu.__plugins);
function Dg(i) {
  return zu.create(i);
}
var Fg = `attribute vec2 aVertexPosition;
attribute vec2 aTextureCoord;

uniform mat3 projectionMatrix;

varying vec2 vTextureCoord;

void main(void)
{
    gl_Position = vec4((projectionMatrix * vec3(aVertexPosition, 1.0)).xy, 0.0, 1.0);
    vTextureCoord = aTextureCoord;
}`, Lg = `attribute vec2 aVertexPosition;

uniform mat3 projectionMatrix;

varying vec2 vTextureCoord;

uniform vec4 inputSize;
uniform vec4 outputFrame;

vec4 filterVertexPosition( void )
{
    vec2 position = aVertexPosition * max(outputFrame.zw, vec2(0.)) + outputFrame.xy;

    return vec4((projectionMatrix * vec3(position, 1.0)).xy, 0.0, 1.0);
}

vec2 filterTextureCoord( void )
{
    return aVertexPosition * (outputFrame.zw * inputSize.zw);
}

void main(void)
{
    gl_Position = filterVertexPosition();
    vTextureCoord = filterTextureCoord();
}
`, Bg = Fg, Yu = Lg, Aa = (
  /** @class */
  /* @__PURE__ */ (function() {
    function i() {
      this.texArray = null, this.blend = 0, this.type = ve.TRIANGLES, this.start = 0, this.size = 0, this.data = null;
    }
    return i;
  })()
), Ia = (
  /** @class */
  (function() {
    function i() {
      this.elements = [], this.ids = [], this.count = 0;
    }
    return i.prototype.clear = function() {
      for (var t = 0; t < this.count; t++)
        this.elements[t] = null;
      this.count = 0;
    }, i;
  })()
), Ra = (
  /** @class */
  (function() {
    function i(t) {
      typeof t == "number" ? this.rawBinaryData = new ArrayBuffer(t) : t instanceof Uint8Array ? this.rawBinaryData = t.buffer : this.rawBinaryData = t, this.uint32View = new Uint32Array(this.rawBinaryData), this.float32View = new Float32Array(this.rawBinaryData);
    }
    return Object.defineProperty(i.prototype, "int8View", {
      /** View on the raw binary data as a `Int8Array`. */
      get: function() {
        return this._int8View || (this._int8View = new Int8Array(this.rawBinaryData)), this._int8View;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "uint8View", {
      /** View on the raw binary data as a `Uint8Array`. */
      get: function() {
        return this._uint8View || (this._uint8View = new Uint8Array(this.rawBinaryData)), this._uint8View;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "int16View", {
      /**  View on the raw binary data as a `Int16Array`. */
      get: function() {
        return this._int16View || (this._int16View = new Int16Array(this.rawBinaryData)), this._int16View;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "uint16View", {
      /** View on the raw binary data as a `Uint16Array`. */
      get: function() {
        return this._uint16View || (this._uint16View = new Uint16Array(this.rawBinaryData)), this._uint16View;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "int32View", {
      /** View on the raw binary data as a `Int32Array`. */
      get: function() {
        return this._int32View || (this._int32View = new Int32Array(this.rawBinaryData)), this._int32View;
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.view = function(t) {
      return this[t + "View"];
    }, i.prototype.destroy = function() {
      this.rawBinaryData = null, this._int8View = null, this._uint8View = null, this._int16View = null, this._uint16View = null, this._int32View = null, this.uint32View = null, this.float32View = null;
    }, i.sizeOf = function(t) {
      switch (t) {
        case "int8":
        case "uint8":
          return 1;
        case "int16":
        case "uint16":
          return 2;
        case "int32":
        case "uint32":
        case "float32":
          return 4;
        default:
          throw new Error(t + " isn't a valid view type");
      }
    }, i;
  })()
), Ng = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e) {
      var r = i.call(this, e) || this;
      return r.shaderGenerator = null, r.geometryClass = null, r.vertexSize = null, r.state = Mr.for2d(), r.size = it.SPRITE_BATCH_SIZE * 4, r._vertexCount = 0, r._indexCount = 0, r._bufferedElements = [], r._bufferedTextures = [], r._bufferSize = 0, r._shader = null, r._packedGeometries = [], r._packedGeometryPoolSize = 2, r._flushId = 0, r._aBuffers = {}, r._iBuffers = {}, r.MAX_TEXTURES = 1, r.renderer.on("prerender", r.onPrerender, r), e.runners.contextChange.add(r), r._dcIndex = 0, r._aIndex = 0, r._iIndex = 0, r._attributeBuffer = null, r._indexBuffer = null, r._tempBoundTextures = [], r;
    }
    return t.prototype.contextChange = function() {
      var e = this.renderer.gl;
      it.PREFER_ENV === je.WEBGL_LEGACY ? this.MAX_TEXTURES = 1 : (this.MAX_TEXTURES = Math.min(e.getParameter(e.MAX_TEXTURE_IMAGE_UNITS), it.SPRITE_MAX_TEXTURES), this.MAX_TEXTURES = Wm(this.MAX_TEXTURES, e)), this._shader = this.shaderGenerator.generateShader(this.MAX_TEXTURES);
      for (var r = 0; r < this._packedGeometryPoolSize; r++)
        this._packedGeometries[r] = new this.geometryClass();
      this.initFlushBuffers();
    }, t.prototype.initFlushBuffers = function() {
      for (var e = t._drawCallPool, r = t._textureArrayPool, n = this.size / 4, s = Math.floor(n / this.MAX_TEXTURES) + 1; e.length < n; )
        e.push(new Aa());
      for (; r.length < s; )
        r.push(new Ia());
      for (var a = 0; a < this.MAX_TEXTURES; a++)
        this._tempBoundTextures[a] = null;
    }, t.prototype.onPrerender = function() {
      this._flushId = 0;
    }, t.prototype.render = function(e) {
      e._texture.valid && (this._vertexCount + e.vertexData.length / 2 > this.size && this.flush(), this._vertexCount += e.vertexData.length / 2, this._indexCount += e.indices.length, this._bufferedTextures[this._bufferSize] = e._texture.baseTexture, this._bufferedElements[this._bufferSize++] = e);
    }, t.prototype.buildTexturesAndDrawCalls = function() {
      var e = this, r = e._bufferedTextures, n = e.MAX_TEXTURES, s = t._textureArrayPool, a = this.renderer.batch, o = this._tempBoundTextures, h = this.renderer.textureGC.count, l = ++pt._globalBatch, u = 0, c = s[0], f = 0;
      a.copyBoundTextures(o, n);
      for (var p = 0; p < this._bufferSize; ++p) {
        var v = r[p];
        r[p] = null, v._batchEnabled !== l && (c.count >= n && (a.boundArray(c, o, l, n), this.buildDrawCalls(c, f, p), f = p, c = s[++u], ++l), v._batchEnabled = l, v.touched = h, c.elements[c.count++] = v);
      }
      c.count > 0 && (a.boundArray(c, o, l, n), this.buildDrawCalls(c, f, this._bufferSize), ++u, ++l);
      for (var p = 0; p < o.length; p++)
        o[p] = null;
      pt._globalBatch = l;
    }, t.prototype.buildDrawCalls = function(e, r, n) {
      var s = this, a = s._bufferedElements, o = s._attributeBuffer, h = s._indexBuffer, l = s.vertexSize, u = t._drawCallPool, c = this._dcIndex, f = this._aIndex, p = this._iIndex, v = u[c];
      v.start = this._iIndex, v.texArray = e;
      for (var m = r; m < n; ++m) {
        var d = a[m], x = d._texture.baseTexture, S = Mu[x.alphaMode ? 1 : 0][d.blendMode];
        a[m] = null, r < m && v.blend !== S && (v.size = p - v.start, r = m, v = u[++c], v.texArray = e, v.start = p), this.packInterleavedGeometry(d, o, h, f, p), f += d.vertexData.length / 2 * l, p += d.indices.length, v.blend = S;
      }
      r < n && (v.size = p - v.start, ++c), this._dcIndex = c, this._aIndex = f, this._iIndex = p;
    }, t.prototype.bindAndClearTexArray = function(e) {
      for (var r = this.renderer.texture, n = 0; n < e.count; n++)
        r.bind(e.elements[n], e.ids[n]), e.elements[n] = null;
      e.count = 0;
    }, t.prototype.updateGeometry = function() {
      var e = this, r = e._packedGeometries, n = e._attributeBuffer, s = e._indexBuffer;
      it.CAN_UPLOAD_SAME_BUFFER ? (r[this._flushId]._buffer.update(n.rawBinaryData), r[this._flushId]._indexBuffer.update(s), this.renderer.geometry.updateBuffers()) : (this._packedGeometryPoolSize <= this._flushId && (this._packedGeometryPoolSize++, r[this._flushId] = new this.geometryClass()), r[this._flushId]._buffer.update(n.rawBinaryData), r[this._flushId]._indexBuffer.update(s), this.renderer.geometry.bind(r[this._flushId]), this.renderer.geometry.updateBuffers(), this._flushId++);
    }, t.prototype.drawBatches = function() {
      for (var e = this._dcIndex, r = this.renderer, n = r.gl, s = r.state, a = t._drawCallPool, o = null, h = 0; h < e; h++) {
        var l = a[h], u = l.texArray, c = l.type, f = l.size, p = l.start, v = l.blend;
        o !== u && (o = u, this.bindAndClearTexArray(u)), this.state.blendMode = v, s.set(this.state), n.drawElements(c, f, n.UNSIGNED_SHORT, p * 2);
      }
    }, t.prototype.flush = function() {
      this._vertexCount !== 0 && (this._attributeBuffer = this.getAttributeBuffer(this._vertexCount), this._indexBuffer = this.getIndexBuffer(this._indexCount), this._aIndex = 0, this._iIndex = 0, this._dcIndex = 0, this.buildTexturesAndDrawCalls(), this.updateGeometry(), this.drawBatches(), this._bufferSize = 0, this._vertexCount = 0, this._indexCount = 0);
    }, t.prototype.start = function() {
      this.renderer.state.set(this.state), this.renderer.texture.ensureSamplerType(this.MAX_TEXTURES), this.renderer.shader.bind(this._shader), it.CAN_UPLOAD_SAME_BUFFER && this.renderer.geometry.bind(this._packedGeometries[this._flushId]);
    }, t.prototype.stop = function() {
      this.flush();
    }, t.prototype.destroy = function() {
      for (var e = 0; e < this._packedGeometryPoolSize; e++)
        this._packedGeometries[e] && this._packedGeometries[e].destroy();
      this.renderer.off("prerender", this.onPrerender, this), this._aBuffers = null, this._iBuffers = null, this._packedGeometries = null, this._attributeBuffer = null, this._indexBuffer = null, this._shader && (this._shader.destroy(), this._shader = null), i.prototype.destroy.call(this);
    }, t.prototype.getAttributeBuffer = function(e) {
      var r = xn(Math.ceil(e / 8)), n = el(r), s = r * 8;
      this._aBuffers.length <= n && (this._iBuffers.length = n + 1);
      var a = this._aBuffers[s];
      return a || (this._aBuffers[s] = a = new Ra(s * this.vertexSize * 4)), a;
    }, t.prototype.getIndexBuffer = function(e) {
      var r = xn(Math.ceil(e / 12)), n = el(r), s = r * 12;
      this._iBuffers.length <= n && (this._iBuffers.length = n + 1);
      var a = this._iBuffers[n];
      return a || (this._iBuffers[n] = a = new Uint16Array(s)), a;
    }, t.prototype.packInterleavedGeometry = function(e, r, n, s, a) {
      for (var o = r.uint32View, h = r.float32View, l = s / this.vertexSize, u = e.uvs, c = e.indices, f = e.vertexData, p = e._texture.baseTexture._batchLocation, v = Math.min(e.worldAlpha, 1), m = v < 1 && e._texture.baseTexture.alphaMode ? uo(e._tintRGB, v) : e._tintRGB + (v * 255 << 24), d = 0; d < f.length; d += 2)
        h[s++] = f[d], h[s++] = f[d + 1], h[s++] = u[d], h[s++] = u[d + 1], o[s++] = m, h[s++] = p;
      for (var d = 0; d < c.length; d++)
        n[a++] = l + c[d];
    }, t._drawCallPool = [], t._textureArrayPool = [], t;
  })(On)
), Ug = (
  /** @class */
  (function() {
    function i(t, e) {
      if (this.vertexSrc = t, this.fragTemplate = e, this.programCache = {}, this.defaultGroupCache = {}, e.indexOf("%count%") < 0)
        throw new Error('Fragment template must contain "%count%".');
      if (e.indexOf("%forloop%") < 0)
        throw new Error('Fragment template must contain "%forloop%".');
    }
    return i.prototype.generateShader = function(t) {
      if (!this.programCache[t]) {
        for (var e = new Int32Array(t), r = 0; r < t; r++)
          e[r] = r;
        this.defaultGroupCache[t] = Sr.from({ uSamplers: e }, !0);
        var n = this.fragTemplate;
        n = n.replace(/%count%/gi, "" + t), n = n.replace(/%forloop%/gi, this.generateSampleSrc(t)), this.programCache[t] = new Pi(this.vertexSrc, n);
      }
      var s = {
        tint: new Float32Array([1, 1, 1, 1]),
        translationMatrix: new At(),
        default: this.defaultGroupCache[t]
      };
      return new Je(this.programCache[t], s);
    }, i.prototype.generateSampleSrc = function(t) {
      var e = "";
      e += `
`, e += `
`;
      for (var r = 0; r < t; r++)
        r > 0 && (e += `
else `), r < t - 1 && (e += "if(vTextureId < " + r + ".5)"), e += `
{`, e += `
	color = texture2D(uSamplers[` + r + "], vTextureCoord);", e += `
}`;
      return e += `
`, e += `
`, e;
    }, i;
  })()
), Wu = (
  /** @class */
  (function(i) {
    Tt(t, i);
    function t(e) {
      e === void 0 && (e = !1);
      var r = i.call(this) || this;
      return r._buffer = new Bt(null, e, !1), r._indexBuffer = new Bt(null, e, !0), r.addAttribute("aVertexPosition", r._buffer, 2, !1, ot.FLOAT).addAttribute("aTextureCoord", r._buffer, 2, !1, ot.FLOAT).addAttribute("aColor", r._buffer, 4, !0, ot.UNSIGNED_BYTE).addAttribute("aTextureId", r._buffer, 1, !0, ot.FLOAT).addIndex(r._indexBuffer), r;
    }
    return t;
  })(wi)
), gl = `precision highp float;
attribute vec2 aVertexPosition;
attribute vec2 aTextureCoord;
attribute vec4 aColor;
attribute float aTextureId;

uniform mat3 projectionMatrix;
uniform mat3 translationMatrix;
uniform vec4 tint;

varying vec2 vTextureCoord;
varying vec4 vColor;
varying float vTextureId;

void main(void){
    gl_Position = vec4((projectionMatrix * translationMatrix * vec3(aVertexPosition, 1.0)).xy, 0.0, 1.0);

    vTextureCoord = aTextureCoord;
    vTextureId = aTextureId;
    vColor = aColor * tint;
}
`, _l = `varying vec2 vTextureCoord;
varying vec4 vColor;
varying float vTextureId;
uniform sampler2D uSamplers[%count%];

void main(void){
    vec4 color;
    %forloop%
    gl_FragColor = color * vColor;
}
`, kg = (
  /** @class */
  (function() {
    function i() {
    }
    return i.create = function(t) {
      var e = Object.assign({
        vertex: gl,
        fragment: _l,
        geometryClass: Wu,
        vertexSize: 6
      }, t), r = e.vertex, n = e.fragment, s = e.vertexSize, a = e.geometryClass;
      return (
        /** @class */
        (function(o) {
          Tt(h, o);
          function h(l) {
            var u = o.call(this, l) || this;
            return u.shaderGenerator = new Ug(r, n), u.geometryClass = a, u.vertexSize = s, u;
          }
          return h;
        })(Ng)
      );
    }, Object.defineProperty(i, "defaultVertexSrc", {
      /**
       * The default vertex shader source
       * @readonly
       */
      get: function() {
        return gl;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i, "defaultFragmentTemplate", {
      /**
       * The default fragment shader source
       * @readonly
       */
      get: function() {
        return _l;
      },
      enumerable: !1,
      configurable: !0
    }), i;
  })()
), qu = kg.create();
Object.assign(qu, {
  extension: {
    name: "batch",
    type: _t.RendererPlugin
  }
});
/*!
 * @pixi/accessibility - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/accessibility is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
var Gg = {
  /**
   *  Flag for if the object is accessible. If true AccessibilityManager will overlay a
   *   shadow div with attributes set
   * @member {boolean}
   * @memberof PIXI.DisplayObject#
   */
  accessible: !1,
  /**
   * Sets the title attribute of the shadow div
   * If accessibleTitle AND accessibleHint has not been this will default to 'displayObject [tabIndex]'
   * @member {?string}
   * @memberof PIXI.DisplayObject#
   */
  accessibleTitle: null,
  /**
   * Sets the aria-label attribute of the shadow div
   * @member {string}
   * @memberof PIXI.DisplayObject#
   */
  accessibleHint: null,
  /**
   * @member {number}
   * @memberof PIXI.DisplayObject#
   * @private
   * @todo Needs docs.
   */
  tabIndex: 0,
  /**
   * @member {boolean}
   * @memberof PIXI.DisplayObject#
   * @todo Needs docs.
   */
  _accessibleActive: !1,
  /**
   * @member {boolean}
   * @memberof PIXI.DisplayObject#
   * @todo Needs docs.
   */
  _accessibleDiv: null,
  /**
   * Specify the type of div the accessible layer is. Screen readers treat the element differently
   * depending on this type. Defaults to button.
   * @member {string}
   * @memberof PIXI.DisplayObject#
   * @default 'button'
   */
  accessibleType: "button",
  /**
   * Specify the pointer-events the accessible div will use
   * Defaults to auto.
   * @member {string}
   * @memberof PIXI.DisplayObject#
   * @default 'auto'
   */
  accessiblePointerEvents: "auto",
  /**
   * Setting to false will prevent any children inside this container to
   * be accessible. Defaults to true.
   * @member {boolean}
   * @memberof PIXI.DisplayObject#
   * @default true
   */
  accessibleChildren: !0,
  renderId: -1
};
Dt.mixin(Gg);
var Xg = 9, qi = 100, Vg = 0, Hg = 0, yl = 2, xl = 1, jg = -1e3, zg = -1e3, Yg = 2, Wg = (
  /** @class */
  (function() {
    function i(t) {
      this.debug = !1, this._isActive = !1, this._isMobileAccessibility = !1, this.pool = [], this.renderId = 0, this.children = [], this.androidUpdateCount = 0, this.androidUpdateFrequency = 500, this._hookDiv = null, (Ae.tablet || Ae.phone) && this.createTouchHook();
      var e = document.createElement("div");
      e.style.width = qi + "px", e.style.height = qi + "px", e.style.position = "absolute", e.style.top = Vg + "px", e.style.left = Hg + "px", e.style.zIndex = yl.toString(), this.div = e, this.renderer = t, this._onKeyDown = this._onKeyDown.bind(this), this._onMouseMove = this._onMouseMove.bind(this), globalThis.addEventListener("keydown", this._onKeyDown, !1);
    }
    return Object.defineProperty(i.prototype, "isActive", {
      /**
       * Value of `true` if accessibility is currently active and accessibility layers are showing.
       * @member {boolean}
       * @readonly
       */
      get: function() {
        return this._isActive;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "isMobileAccessibility", {
      /**
       * Value of `true` if accessibility is enabled for touch devices.
       * @member {boolean}
       * @readonly
       */
      get: function() {
        return this._isMobileAccessibility;
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.createTouchHook = function() {
      var t = this, e = document.createElement("button");
      e.style.width = xl + "px", e.style.height = xl + "px", e.style.position = "absolute", e.style.top = jg + "px", e.style.left = zg + "px", e.style.zIndex = Yg.toString(), e.style.backgroundColor = "#FF0000", e.title = "select to enable accessibility for this content", e.addEventListener("focus", function() {
        t._isMobileAccessibility = !0, t.activate(), t.destroyTouchHook();
      }), document.body.appendChild(e), this._hookDiv = e;
    }, i.prototype.destroyTouchHook = function() {
      this._hookDiv && (document.body.removeChild(this._hookDiv), this._hookDiv = null);
    }, i.prototype.activate = function() {
      var t;
      this._isActive || (this._isActive = !0, globalThis.document.addEventListener("mousemove", this._onMouseMove, !0), globalThis.removeEventListener("keydown", this._onKeyDown, !1), this.renderer.on("postrender", this.update, this), (t = this.renderer.view.parentNode) === null || t === void 0 || t.appendChild(this.div));
    }, i.prototype.deactivate = function() {
      var t;
      !this._isActive || this._isMobileAccessibility || (this._isActive = !1, globalThis.document.removeEventListener("mousemove", this._onMouseMove, !0), globalThis.addEventListener("keydown", this._onKeyDown, !1), this.renderer.off("postrender", this.update), (t = this.div.parentNode) === null || t === void 0 || t.removeChild(this.div));
    }, i.prototype.updateAccessibleObjects = function(t) {
      if (!(!t.visible || !t.accessibleChildren)) {
        t.accessible && t.interactive && (t._accessibleActive || this.addChild(t), t.renderId = this.renderId);
        var e = t.children;
        if (e)
          for (var r = 0; r < e.length; r++)
            this.updateAccessibleObjects(e[r]);
      }
    }, i.prototype.update = function() {
      var t = performance.now();
      if (!(Ae.android.device && t < this.androidUpdateCount) && (this.androidUpdateCount = t + this.androidUpdateFrequency, !!this.renderer.renderingToScreen)) {
        this.renderer._lastObjectRendered && this.updateAccessibleObjects(this.renderer._lastObjectRendered);
        var e = this.renderer.view.getBoundingClientRect(), r = e.left, n = e.top, s = e.width, a = e.height, o = this.renderer, h = o.width, l = o.height, u = o.resolution, c = s / h * u, f = a / l * u, p = this.div;
        p.style.left = r + "px", p.style.top = n + "px", p.style.width = h + "px", p.style.height = l + "px";
        for (var v = 0; v < this.children.length; v++) {
          var m = this.children[v];
          if (m.renderId !== this.renderId)
            m._accessibleActive = !1, Vr(this.children, v, 1), this.div.removeChild(m._accessibleDiv), this.pool.push(m._accessibleDiv), m._accessibleDiv = null, v--;
          else {
            p = m._accessibleDiv;
            var d = m.hitArea, x = m.worldTransform;
            m.hitArea ? (p.style.left = (x.tx + d.x * x.a) * c + "px", p.style.top = (x.ty + d.y * x.d) * f + "px", p.style.width = d.width * x.a * c + "px", p.style.height = d.height * x.d * f + "px") : (d = m.getBounds(), this.capHitArea(d), p.style.left = d.x * c + "px", p.style.top = d.y * f + "px", p.style.width = d.width * c + "px", p.style.height = d.height * f + "px", p.title !== m.accessibleTitle && m.accessibleTitle !== null && (p.title = m.accessibleTitle), p.getAttribute("aria-label") !== m.accessibleHint && m.accessibleHint !== null && p.setAttribute("aria-label", m.accessibleHint)), (m.accessibleTitle !== p.title || m.tabIndex !== p.tabIndex) && (p.title = m.accessibleTitle, p.tabIndex = m.tabIndex, this.debug && this.updateDebugHTML(p));
          }
        }
        this.renderId++;
      }
    }, i.prototype.updateDebugHTML = function(t) {
      t.innerHTML = "type: " + t.type + "</br> title : " + t.title + "</br> tabIndex: " + t.tabIndex;
    }, i.prototype.capHitArea = function(t) {
      t.x < 0 && (t.width += t.x, t.x = 0), t.y < 0 && (t.height += t.y, t.y = 0);
      var e = this.renderer, r = e.width, n = e.height;
      t.x + t.width > r && (t.width = r - t.x), t.y + t.height > n && (t.height = n - t.y);
    }, i.prototype.addChild = function(t) {
      var e = this.pool.pop();
      e || (e = document.createElement("button"), e.style.width = qi + "px", e.style.height = qi + "px", e.style.backgroundColor = this.debug ? "rgba(255,255,255,0.5)" : "transparent", e.style.position = "absolute", e.style.zIndex = yl.toString(), e.style.borderStyle = "none", navigator.userAgent.toLowerCase().indexOf("chrome") > -1 ? e.setAttribute("aria-live", "off") : e.setAttribute("aria-live", "polite"), navigator.userAgent.match(/rv:.*Gecko\//) ? e.setAttribute("aria-relevant", "additions") : e.setAttribute("aria-relevant", "text"), e.addEventListener("click", this._onClick.bind(this)), e.addEventListener("focus", this._onFocus.bind(this)), e.addEventListener("focusout", this._onFocusOut.bind(this))), e.style.pointerEvents = t.accessiblePointerEvents, e.type = t.accessibleType, t.accessibleTitle && t.accessibleTitle !== null ? e.title = t.accessibleTitle : (!t.accessibleHint || t.accessibleHint === null) && (e.title = "displayObject " + t.tabIndex), t.accessibleHint && t.accessibleHint !== null && e.setAttribute("aria-label", t.accessibleHint), this.debug && this.updateDebugHTML(e), t._accessibleActive = !0, t._accessibleDiv = e, e.displayObject = t, this.children.push(t), this.div.appendChild(t._accessibleDiv), t._accessibleDiv.tabIndex = t.tabIndex;
    }, i.prototype._onClick = function(t) {
      var e = this.renderer.plugins.interaction, r = t.target.displayObject, n = e.eventData;
      e.dispatchEvent(r, "click", n), e.dispatchEvent(r, "pointertap", n), e.dispatchEvent(r, "tap", n);
    }, i.prototype._onFocus = function(t) {
      t.target.getAttribute("aria-live") || t.target.setAttribute("aria-live", "assertive");
      var e = this.renderer.plugins.interaction, r = t.target.displayObject, n = e.eventData;
      e.dispatchEvent(r, "mouseover", n);
    }, i.prototype._onFocusOut = function(t) {
      t.target.getAttribute("aria-live") || t.target.setAttribute("aria-live", "polite");
      var e = this.renderer.plugins.interaction, r = t.target.displayObject, n = e.eventData;
      e.dispatchEvent(r, "mouseout", n);
    }, i.prototype._onKeyDown = function(t) {
      t.keyCode === Xg && this.activate();
    }, i.prototype._onMouseMove = function(t) {
      t.movementX === 0 && t.movementY === 0 || this.deactivate();
    }, i.prototype.destroy = function() {
      this.destroyTouchHook(), this.div = null, globalThis.document.removeEventListener("mousemove", this._onMouseMove, !0), globalThis.removeEventListener("keydown", this._onKeyDown), this.pool = null, this.children = null, this.renderer = null;
    }, i.extension = {
      name: "accessibility",
      type: [
        _t.RendererPlugin,
        _t.CanvasRendererPlugin
      ]
    }, i;
  })()
);
/*!
 * @pixi/interaction - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/interaction is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
var bl = (
  /** @class */
  (function() {
    function i() {
      this.pressure = 0, this.rotationAngle = 0, this.twist = 0, this.tangentialPressure = 0, this.global = new bt(), this.target = null, this.originalEvent = null, this.identifier = null, this.isPrimary = !1, this.button = 0, this.buttons = 0, this.width = 0, this.height = 0, this.tiltX = 0, this.tiltY = 0, this.pointerType = null, this.pressure = 0, this.rotationAngle = 0, this.twist = 0, this.tangentialPressure = 0;
    }
    return Object.defineProperty(i.prototype, "pointerId", {
      /**
       * The unique identifier of the pointer. It will be the same as `identifier`.
       * @readonly
       * @see https://developer.mozilla.org/en-US/docs/Web/API/PointerEvent/pointerId
       */
      get: function() {
        return this.identifier;
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.getLocalPosition = function(t, e, r) {
      return t.worldTransform.applyInverse(r || this.global, e);
    }, i.prototype.copyEvent = function(t) {
      "isPrimary" in t && t.isPrimary && (this.isPrimary = !0), this.button = "button" in t && t.button;
      var e = "buttons" in t && t.buttons;
      this.buttons = Number.isInteger(e) ? e : "which" in t && t.which, this.width = "width" in t && t.width, this.height = "height" in t && t.height, this.tiltX = "tiltX" in t && t.tiltX, this.tiltY = "tiltY" in t && t.tiltY, this.pointerType = "pointerType" in t && t.pointerType, this.pressure = "pressure" in t && t.pressure, this.rotationAngle = "rotationAngle" in t && t.rotationAngle, this.twist = "twist" in t && t.twist || 0, this.tangentialPressure = "tangentialPressure" in t && t.tangentialPressure || 0;
    }, i.prototype.reset = function() {
      this.isPrimary = !1;
    }, i;
  })()
);
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Oa = function(i, t) {
  return Oa = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Oa(i, t);
};
function qg(i, t) {
  Oa(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var $g = (
  /** @class */
  (function() {
    function i() {
      this.stopped = !1, this.stopsPropagatingAt = null, this.stopPropagationHint = !1, this.target = null, this.currentTarget = null, this.type = null, this.data = null;
    }
    return i.prototype.stopPropagation = function() {
      this.stopped = !0, this.stopPropagationHint = !0, this.stopsPropagatingAt = this.currentTarget;
    }, i.prototype.reset = function() {
      this.stopped = !1, this.stopsPropagatingAt = null, this.stopPropagationHint = !1, this.currentTarget = null, this.target = null;
    }, i;
  })()
), na = (
  /** @class */
  (function() {
    function i(t) {
      this._pointerId = t, this._flags = i.FLAGS.NONE;
    }
    return i.prototype._doSet = function(t, e) {
      e ? this._flags = this._flags | t : this._flags = this._flags & ~t;
    }, Object.defineProperty(i.prototype, "pointerId", {
      /**
       * Unique pointer id of the event
       * @readonly
       * @private
       * @member {number}
       */
      get: function() {
        return this._pointerId;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "flags", {
      /**
       * State of the tracking data, expressed as bit flags
       * @private
       * @member {number}
       */
      get: function() {
        return this._flags;
      },
      set: function(t) {
        this._flags = t;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "none", {
      /**
       * Is the tracked event inactive (not over or down)?
       * @private
       * @member {number}
       */
      get: function() {
        return this._flags === i.FLAGS.NONE;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "over", {
      /**
       * Is the tracked event over the DisplayObject?
       * @private
       * @member {boolean}
       */
      get: function() {
        return (this._flags & i.FLAGS.OVER) !== 0;
      },
      set: function(t) {
        this._doSet(i.FLAGS.OVER, t);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "rightDown", {
      /**
       * Did the right mouse button come down in the DisplayObject?
       * @private
       * @member {boolean}
       */
      get: function() {
        return (this._flags & i.FLAGS.RIGHT_DOWN) !== 0;
      },
      set: function(t) {
        this._doSet(i.FLAGS.RIGHT_DOWN, t);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "leftDown", {
      /**
       * Did the left mouse button come down in the DisplayObject?
       * @private
       * @member {boolean}
       */
      get: function() {
        return (this._flags & i.FLAGS.LEFT_DOWN) !== 0;
      },
      set: function(t) {
        this._doSet(i.FLAGS.LEFT_DOWN, t);
      },
      enumerable: !1,
      configurable: !0
    }), i.FLAGS = Object.freeze({
      NONE: 0,
      OVER: 1,
      LEFT_DOWN: 2,
      RIGHT_DOWN: 4
    }), i;
  })()
), Zg = (
  /** @class */
  (function() {
    function i() {
      this._tempPoint = new bt();
    }
    return i.prototype.recursiveFindHit = function(t, e, r, n, s) {
      var a;
      if (!e || !e.visible)
        return !1;
      var o = t.data.global;
      s = e.interactive || s;
      var h = !1, l = s, u = !0;
      if (e.hitArea)
        n && (e.worldTransform.applyInverse(o, this._tempPoint), e.hitArea.contains(this._tempPoint.x, this._tempPoint.y) ? h = !0 : (n = !1, u = !1)), l = !1;
      else if (e._mask && n) {
        var c = e._mask.isMaskData ? e._mask.maskObject : e._mask;
        c && !(!((a = c.containsPoint) === null || a === void 0) && a.call(c, o)) && (n = !1);
      }
      if (u && e.interactiveChildren && e.children)
        for (var f = e.children, p = f.length - 1; p >= 0; p--) {
          var v = f[p], m = this.recursiveFindHit(t, v, r, n, l);
          if (m) {
            if (!v.parent)
              continue;
            l = !1, m && (t.target && (n = !1), h = !0);
          }
        }
      return s && (n && !t.target && !e.hitArea && e.containsPoint && e.containsPoint(o) && (h = !0), e.interactive && (h && !t.target && (t.target = e), r && r(t, e, !!h))), h;
    }, i.prototype.findHit = function(t, e, r, n) {
      this.recursiveFindHit(t, e, r, n, !1);
    }, i;
  })()
), Kg = {
  interactive: !1,
  interactiveChildren: !0,
  hitArea: null,
  /**
   * If enabled, the mouse cursor use the pointer behavior when hovered over the displayObject if it is interactive
   * Setting this changes the 'cursor' property to `'pointer'`.
   * @example
   * const sprite = new PIXI.Sprite(texture);
   * sprite.interactive = true;
   * sprite.buttonMode = true;
   * @member {boolean}
   * @memberof PIXI.DisplayObject#
   */
  get buttonMode() {
    return this.cursor === "pointer";
  },
  set buttonMode(i) {
    i ? this.cursor = "pointer" : this.cursor === "pointer" && (this.cursor = null);
  },
  /**
   * This defines what cursor mode is used when the mouse cursor
   * is hovered over the displayObject.
   * @example
   * const sprite = new PIXI.Sprite(texture);
   * sprite.interactive = true;
   * sprite.cursor = 'wait';
   * @see https://developer.mozilla.org/en/docs/Web/CSS/cursor
   * @member {string}
   * @memberof PIXI.DisplayObject#
   */
  cursor: null,
  /**
   * Internal set of all active pointers, by identifier
   * @member {Map<number, InteractionTrackingData>}
   * @memberof PIXI.DisplayObject#
   * @private
   */
  get trackedPointers() {
    return this._trackedPointers === void 0 && (this._trackedPointers = {}), this._trackedPointers;
  },
  /**
   * Map of all tracked pointers, by identifier. Use trackedPointers to access.
   * @private
   * @type {Map<number, InteractionTrackingData>}
   */
  _trackedPointers: void 0
};
Dt.mixin(Kg);
var $i = 1, Zi = {
  target: null,
  data: {
    global: null
  }
}, Jg = (
  /** @class */
  (function(i) {
    qg(t, i);
    function t(e, r) {
      var n = i.call(this) || this;
      return r = r || {}, n.renderer = e, n.autoPreventDefault = r.autoPreventDefault !== void 0 ? r.autoPreventDefault : !0, n.interactionFrequency = r.interactionFrequency || 10, n.mouse = new bl(), n.mouse.identifier = $i, n.mouse.global.set(-999999), n.activeInteractionData = {}, n.activeInteractionData[$i] = n.mouse, n.interactionDataPool = [], n.eventData = new $g(), n.interactionDOMElement = null, n.moveWhenInside = !1, n.eventsAdded = !1, n.tickerAdded = !1, n.mouseOverRenderer = !("PointerEvent" in globalThis), n.supportsTouchEvents = "ontouchstart" in globalThis, n.supportsPointerEvents = !!globalThis.PointerEvent, n.onPointerUp = n.onPointerUp.bind(n), n.processPointerUp = n.processPointerUp.bind(n), n.onPointerCancel = n.onPointerCancel.bind(n), n.processPointerCancel = n.processPointerCancel.bind(n), n.onPointerDown = n.onPointerDown.bind(n), n.processPointerDown = n.processPointerDown.bind(n), n.onPointerMove = n.onPointerMove.bind(n), n.processPointerMove = n.processPointerMove.bind(n), n.onPointerOut = n.onPointerOut.bind(n), n.processPointerOverOut = n.processPointerOverOut.bind(n), n.onPointerOver = n.onPointerOver.bind(n), n.cursorStyles = {
        default: "inherit",
        pointer: "pointer"
      }, n.currentCursorMode = null, n.cursor = null, n.resolution = 1, n.delayedEvents = [], n.search = new Zg(), n._tempDisplayObject = new Ou(), n._eventListenerOptions = { capture: !0, passive: !1 }, n._useSystemTicker = r.useSystemTicker !== void 0 ? r.useSystemTicker : !0, n.setTargetElement(n.renderer.view, n.renderer.resolution), n;
    }
    return Object.defineProperty(t.prototype, "useSystemTicker", {
      /**
       * Should the InteractionManager automatically add {@link tickerUpdate} to {@link PIXI.Ticker.system}.
       * @default true
       */
      get: function() {
        return this._useSystemTicker;
      },
      set: function(e) {
        this._useSystemTicker = e, e ? this.addTickerListener() : this.removeTickerListener();
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "lastObjectRendered", {
      /**
       * Last rendered object or temp object.
       * @readonly
       * @protected
       */
      get: function() {
        return this.renderer._lastObjectRendered || this._tempDisplayObject;
      },
      enumerable: !1,
      configurable: !0
    }), t.prototype.hitTest = function(e, r) {
      return Zi.target = null, Zi.data.global = e, r || (r = this.lastObjectRendered), this.processInteractive(Zi, r, null, !0), Zi.target;
    }, t.prototype.setTargetElement = function(e, r) {
      r === void 0 && (r = 1), this.removeTickerListener(), this.removeEvents(), this.interactionDOMElement = e, this.resolution = r, this.addEvents(), this.addTickerListener();
    }, t.prototype.addTickerListener = function() {
      this.tickerAdded || !this.interactionDOMElement || !this._useSystemTicker || (Ut.system.add(this.tickerUpdate, this, ze.INTERACTION), this.tickerAdded = !0);
    }, t.prototype.removeTickerListener = function() {
      this.tickerAdded && (Ut.system.remove(this.tickerUpdate, this), this.tickerAdded = !1);
    }, t.prototype.addEvents = function() {
      if (!(this.eventsAdded || !this.interactionDOMElement)) {
        var e = this.interactionDOMElement.style;
        globalThis.navigator.msPointerEnabled ? (e.msContentZooming = "none", e.msTouchAction = "none") : this.supportsPointerEvents && (e.touchAction = "none"), this.supportsPointerEvents ? (globalThis.document.addEventListener("pointermove", this.onPointerMove, this._eventListenerOptions), this.interactionDOMElement.addEventListener("pointerdown", this.onPointerDown, this._eventListenerOptions), this.interactionDOMElement.addEventListener("pointerleave", this.onPointerOut, this._eventListenerOptions), this.interactionDOMElement.addEventListener("pointerover", this.onPointerOver, this._eventListenerOptions), globalThis.addEventListener("pointercancel", this.onPointerCancel, this._eventListenerOptions), globalThis.addEventListener("pointerup", this.onPointerUp, this._eventListenerOptions)) : (globalThis.document.addEventListener("mousemove", this.onPointerMove, this._eventListenerOptions), this.interactionDOMElement.addEventListener("mousedown", this.onPointerDown, this._eventListenerOptions), this.interactionDOMElement.addEventListener("mouseout", this.onPointerOut, this._eventListenerOptions), this.interactionDOMElement.addEventListener("mouseover", this.onPointerOver, this._eventListenerOptions), globalThis.addEventListener("mouseup", this.onPointerUp, this._eventListenerOptions)), this.supportsTouchEvents && (this.interactionDOMElement.addEventListener("touchstart", this.onPointerDown, this._eventListenerOptions), this.interactionDOMElement.addEventListener("touchcancel", this.onPointerCancel, this._eventListenerOptions), this.interactionDOMElement.addEventListener("touchend", this.onPointerUp, this._eventListenerOptions), this.interactionDOMElement.addEventListener("touchmove", this.onPointerMove, this._eventListenerOptions)), this.eventsAdded = !0;
      }
    }, t.prototype.removeEvents = function() {
      if (!(!this.eventsAdded || !this.interactionDOMElement)) {
        var e = this.interactionDOMElement.style;
        globalThis.navigator.msPointerEnabled ? (e.msContentZooming = "", e.msTouchAction = "") : this.supportsPointerEvents && (e.touchAction = ""), this.supportsPointerEvents ? (globalThis.document.removeEventListener("pointermove", this.onPointerMove, this._eventListenerOptions), this.interactionDOMElement.removeEventListener("pointerdown", this.onPointerDown, this._eventListenerOptions), this.interactionDOMElement.removeEventListener("pointerleave", this.onPointerOut, this._eventListenerOptions), this.interactionDOMElement.removeEventListener("pointerover", this.onPointerOver, this._eventListenerOptions), globalThis.removeEventListener("pointercancel", this.onPointerCancel, this._eventListenerOptions), globalThis.removeEventListener("pointerup", this.onPointerUp, this._eventListenerOptions)) : (globalThis.document.removeEventListener("mousemove", this.onPointerMove, this._eventListenerOptions), this.interactionDOMElement.removeEventListener("mousedown", this.onPointerDown, this._eventListenerOptions), this.interactionDOMElement.removeEventListener("mouseout", this.onPointerOut, this._eventListenerOptions), this.interactionDOMElement.removeEventListener("mouseover", this.onPointerOver, this._eventListenerOptions), globalThis.removeEventListener("mouseup", this.onPointerUp, this._eventListenerOptions)), this.supportsTouchEvents && (this.interactionDOMElement.removeEventListener("touchstart", this.onPointerDown, this._eventListenerOptions), this.interactionDOMElement.removeEventListener("touchcancel", this.onPointerCancel, this._eventListenerOptions), this.interactionDOMElement.removeEventListener("touchend", this.onPointerUp, this._eventListenerOptions), this.interactionDOMElement.removeEventListener("touchmove", this.onPointerMove, this._eventListenerOptions)), this.interactionDOMElement = null, this.eventsAdded = !1;
      }
    }, t.prototype.tickerUpdate = function(e) {
      this._deltaTime += e, !(this._deltaTime < this.interactionFrequency) && (this._deltaTime = 0, this.update());
    }, t.prototype.update = function() {
      if (this.interactionDOMElement) {
        if (this._didMove) {
          this._didMove = !1;
          return;
        }
        this.cursor = null;
        for (var e in this.activeInteractionData)
          if (this.activeInteractionData.hasOwnProperty(e)) {
            var r = this.activeInteractionData[e];
            if (r.originalEvent && r.pointerType !== "touch") {
              var n = this.configureInteractionEventForDOMEvent(this.eventData, r.originalEvent, r);
              this.processInteractive(n, this.lastObjectRendered, this.processPointerOverOut, !0);
            }
          }
        this.setCursorMode(this.cursor);
      }
    }, t.prototype.setCursorMode = function(e) {
      e = e || "default";
      var r = !0;
      if (globalThis.OffscreenCanvas && this.interactionDOMElement instanceof OffscreenCanvas && (r = !1), this.currentCursorMode !== e) {
        this.currentCursorMode = e;
        var n = this.cursorStyles[e];
        if (n)
          switch (typeof n) {
            case "string":
              r && (this.interactionDOMElement.style.cursor = n);
              break;
            case "function":
              n(e);
              break;
            case "object":
              r && Object.assign(this.interactionDOMElement.style, n);
              break;
          }
        else r && typeof e == "string" && !Object.prototype.hasOwnProperty.call(this.cursorStyles, e) && (this.interactionDOMElement.style.cursor = e);
      }
    }, t.prototype.dispatchEvent = function(e, r, n) {
      (!n.stopPropagationHint || e === n.stopsPropagatingAt) && (n.currentTarget = e, n.type = r, e.emit(r, n), e[r] && e[r](n));
    }, t.prototype.delayDispatchEvent = function(e, r, n) {
      this.delayedEvents.push({ displayObject: e, eventString: r, eventData: n });
    }, t.prototype.mapPositionToPoint = function(e, r, n) {
      var s;
      this.interactionDOMElement.parentElement ? s = this.interactionDOMElement.getBoundingClientRect() : s = {
        x: 0,
        y: 0,
        width: this.interactionDOMElement.width,
        height: this.interactionDOMElement.height,
        left: 0,
        top: 0
      };
      var a = 1 / this.resolution;
      e.x = (r - s.left) * (this.interactionDOMElement.width / s.width) * a, e.y = (n - s.top) * (this.interactionDOMElement.height / s.height) * a;
    }, t.prototype.processInteractive = function(e, r, n, s) {
      var a = this.search.findHit(e, r, n, s), o = this.delayedEvents;
      if (!o.length)
        return a;
      e.stopPropagationHint = !1;
      var h = o.length;
      this.delayedEvents = [];
      for (var l = 0; l < h; l++) {
        var u = o[l], c = u.displayObject, f = u.eventString, p = u.eventData;
        p.stopsPropagatingAt === c && (p.stopPropagationHint = !0), this.dispatchEvent(c, f, p);
      }
      return a;
    }, t.prototype.onPointerDown = function(e) {
      if (!(this.supportsTouchEvents && e.pointerType === "touch")) {
        var r = this.normalizeToPointerData(e);
        if (this.autoPreventDefault && r[0].isNormalized) {
          var n = e.cancelable || !("cancelable" in e);
          n && e.preventDefault();
        }
        for (var s = r.length, a = 0; a < s; a++) {
          var o = r[a], h = this.getInteractionDataForPointerId(o), l = this.configureInteractionEventForDOMEvent(this.eventData, o, h);
          if (l.data.originalEvent = e, this.processInteractive(l, this.lastObjectRendered, this.processPointerDown, !0), this.emit("pointerdown", l), o.pointerType === "touch")
            this.emit("touchstart", l);
          else if (o.pointerType === "mouse" || o.pointerType === "pen") {
            var u = o.button === 2;
            this.emit(u ? "rightdown" : "mousedown", this.eventData);
          }
        }
      }
    }, t.prototype.processPointerDown = function(e, r, n) {
      var s = e.data, a = e.data.identifier;
      if (n) {
        if (r.trackedPointers[a] || (r.trackedPointers[a] = new na(a)), this.dispatchEvent(r, "pointerdown", e), s.pointerType === "touch")
          this.dispatchEvent(r, "touchstart", e);
        else if (s.pointerType === "mouse" || s.pointerType === "pen") {
          var o = s.button === 2;
          o ? r.trackedPointers[a].rightDown = !0 : r.trackedPointers[a].leftDown = !0, this.dispatchEvent(r, o ? "rightdown" : "mousedown", e);
        }
      }
    }, t.prototype.onPointerComplete = function(e, r, n) {
      var s = this.normalizeToPointerData(e), a = s.length, o = e.target;
      e.composedPath && e.composedPath().length > 0 && (o = e.composedPath()[0]);
      for (var h = o !== this.interactionDOMElement ? "outside" : "", l = 0; l < a; l++) {
        var u = s[l], c = this.getInteractionDataForPointerId(u), f = this.configureInteractionEventForDOMEvent(this.eventData, u, c);
        if (f.data.originalEvent = e, this.processInteractive(f, this.lastObjectRendered, n, r || !h), this.emit(r ? "pointercancel" : "pointerup" + h, f), u.pointerType === "mouse" || u.pointerType === "pen") {
          var p = u.button === 2;
          this.emit(p ? "rightup" + h : "mouseup" + h, f);
        } else u.pointerType === "touch" && (this.emit(r ? "touchcancel" : "touchend" + h, f), this.releaseInteractionDataForPointerId(u.pointerId));
      }
    }, t.prototype.onPointerCancel = function(e) {
      this.supportsTouchEvents && e.pointerType === "touch" || this.onPointerComplete(e, !0, this.processPointerCancel);
    }, t.prototype.processPointerCancel = function(e, r) {
      var n = e.data, s = e.data.identifier;
      r.trackedPointers[s] !== void 0 && (delete r.trackedPointers[s], this.dispatchEvent(r, "pointercancel", e), n.pointerType === "touch" && this.dispatchEvent(r, "touchcancel", e));
    }, t.prototype.onPointerUp = function(e) {
      this.supportsTouchEvents && e.pointerType === "touch" || this.onPointerComplete(e, !1, this.processPointerUp);
    }, t.prototype.processPointerUp = function(e, r, n) {
      var s = e.data, a = e.data.identifier, o = r.trackedPointers[a], h = s.pointerType === "touch", l = s.pointerType === "mouse" || s.pointerType === "pen", u = !1;
      if (l) {
        var c = s.button === 2, f = na.FLAGS, p = c ? f.RIGHT_DOWN : f.LEFT_DOWN, v = o !== void 0 && o.flags & p;
        n ? (this.dispatchEvent(r, c ? "rightup" : "mouseup", e), v && (this.dispatchEvent(r, c ? "rightclick" : "click", e), u = !0)) : v && this.dispatchEvent(r, c ? "rightupoutside" : "mouseupoutside", e), o && (c ? o.rightDown = !1 : o.leftDown = !1);
      }
      n ? (this.dispatchEvent(r, "pointerup", e), h && this.dispatchEvent(r, "touchend", e), o && ((!l || u) && this.dispatchEvent(r, "pointertap", e), h && (this.dispatchEvent(r, "tap", e), o.over = !1))) : o && (this.dispatchEvent(r, "pointerupoutside", e), h && this.dispatchEvent(r, "touchendoutside", e)), o && o.none && delete r.trackedPointers[a];
    }, t.prototype.onPointerMove = function(e) {
      if (!(this.supportsTouchEvents && e.pointerType === "touch")) {
        var r = this.normalizeToPointerData(e);
        (r[0].pointerType === "mouse" || r[0].pointerType === "pen") && (this._didMove = !0, this.cursor = null);
        for (var n = r.length, s = 0; s < n; s++) {
          var a = r[s], o = this.getInteractionDataForPointerId(a), h = this.configureInteractionEventForDOMEvent(this.eventData, a, o);
          h.data.originalEvent = e, this.processInteractive(h, this.lastObjectRendered, this.processPointerMove, !0), this.emit("pointermove", h), a.pointerType === "touch" && this.emit("touchmove", h), (a.pointerType === "mouse" || a.pointerType === "pen") && this.emit("mousemove", h);
        }
        r[0].pointerType === "mouse" && this.setCursorMode(this.cursor);
      }
    }, t.prototype.processPointerMove = function(e, r, n) {
      var s = e.data, a = s.pointerType === "touch", o = s.pointerType === "mouse" || s.pointerType === "pen";
      o && this.processPointerOverOut(e, r, n), (!this.moveWhenInside || n) && (this.dispatchEvent(r, "pointermove", e), a && this.dispatchEvent(r, "touchmove", e), o && this.dispatchEvent(r, "mousemove", e));
    }, t.prototype.onPointerOut = function(e) {
      if (!(this.supportsTouchEvents && e.pointerType === "touch")) {
        var r = this.normalizeToPointerData(e), n = r[0];
        n.pointerType === "mouse" && (this.mouseOverRenderer = !1, this.setCursorMode(null));
        var s = this.getInteractionDataForPointerId(n), a = this.configureInteractionEventForDOMEvent(this.eventData, n, s);
        a.data.originalEvent = n, this.processInteractive(a, this.lastObjectRendered, this.processPointerOverOut, !1), this.emit("pointerout", a), n.pointerType === "mouse" || n.pointerType === "pen" ? this.emit("mouseout", a) : this.releaseInteractionDataForPointerId(s.identifier);
      }
    }, t.prototype.processPointerOverOut = function(e, r, n) {
      var s = e.data, a = e.data.identifier, o = s.pointerType === "mouse" || s.pointerType === "pen", h = r.trackedPointers[a];
      n && !h && (h = r.trackedPointers[a] = new na(a)), h !== void 0 && (n && this.mouseOverRenderer ? (h.over || (h.over = !0, this.delayDispatchEvent(r, "pointerover", e), o && this.delayDispatchEvent(r, "mouseover", e)), o && this.cursor === null && (this.cursor = r.cursor)) : h.over && (h.over = !1, this.dispatchEvent(r, "pointerout", this.eventData), o && this.dispatchEvent(r, "mouseout", e), h.none && delete r.trackedPointers[a]));
    }, t.prototype.onPointerOver = function(e) {
      if (!(this.supportsTouchEvents && e.pointerType === "touch")) {
        var r = this.normalizeToPointerData(e), n = r[0], s = this.getInteractionDataForPointerId(n), a = this.configureInteractionEventForDOMEvent(this.eventData, n, s);
        a.data.originalEvent = n, n.pointerType === "mouse" && (this.mouseOverRenderer = !0), this.emit("pointerover", a), (n.pointerType === "mouse" || n.pointerType === "pen") && this.emit("mouseover", a);
      }
    }, t.prototype.getInteractionDataForPointerId = function(e) {
      var r = e.pointerId, n;
      return r === $i || e.pointerType === "mouse" ? n = this.mouse : this.activeInteractionData[r] ? n = this.activeInteractionData[r] : (n = this.interactionDataPool.pop() || new bl(), n.identifier = r, this.activeInteractionData[r] = n), n.copyEvent(e), n;
    }, t.prototype.releaseInteractionDataForPointerId = function(e) {
      var r = this.activeInteractionData[e];
      r && (delete this.activeInteractionData[e], r.reset(), this.interactionDataPool.push(r));
    }, t.prototype.configureInteractionEventForDOMEvent = function(e, r, n) {
      return e.data = n, this.mapPositionToPoint(n.global, r.clientX, r.clientY), r.pointerType === "touch" && (r.globalX = n.global.x, r.globalY = n.global.y), n.originalEvent = r, e.reset(), e;
    }, t.prototype.normalizeToPointerData = function(e) {
      var r = [];
      if (this.supportsTouchEvents && e instanceof TouchEvent)
        for (var n = 0, s = e.changedTouches.length; n < s; n++) {
          var a = e.changedTouches[n];
          typeof a.button > "u" && (a.button = e.touches.length ? 1 : 0), typeof a.buttons > "u" && (a.buttons = e.touches.length ? 1 : 0), typeof a.isPrimary > "u" && (a.isPrimary = e.touches.length === 1 && e.type === "touchstart"), typeof a.width > "u" && (a.width = a.radiusX || 1), typeof a.height > "u" && (a.height = a.radiusY || 1), typeof a.tiltX > "u" && (a.tiltX = 0), typeof a.tiltY > "u" && (a.tiltY = 0), typeof a.pointerType > "u" && (a.pointerType = "touch"), typeof a.pointerId > "u" && (a.pointerId = a.identifier || 0), typeof a.pressure > "u" && (a.pressure = a.force || 0.5), typeof a.twist > "u" && (a.twist = 0), typeof a.tangentialPressure > "u" && (a.tangentialPressure = 0), typeof a.layerX > "u" && (a.layerX = a.offsetX = a.clientX), typeof a.layerY > "u" && (a.layerY = a.offsetY = a.clientY), a.isNormalized = !0, r.push(a);
        }
      else if (!globalThis.MouseEvent || e instanceof MouseEvent && (!this.supportsPointerEvents || !(e instanceof globalThis.PointerEvent))) {
        var o = e;
        typeof o.isPrimary > "u" && (o.isPrimary = !0), typeof o.width > "u" && (o.width = 1), typeof o.height > "u" && (o.height = 1), typeof o.tiltX > "u" && (o.tiltX = 0), typeof o.tiltY > "u" && (o.tiltY = 0), typeof o.pointerType > "u" && (o.pointerType = "mouse"), typeof o.pointerId > "u" && (o.pointerId = $i), typeof o.pressure > "u" && (o.pressure = 0.5), typeof o.twist > "u" && (o.twist = 0), typeof o.tangentialPressure > "u" && (o.tangentialPressure = 0), o.isNormalized = !0, r.push(o);
      } else
        r.push(e);
      return r;
    }, t.prototype.destroy = function() {
      this.removeEvents(), this.removeTickerListener(), this.removeAllListeners(), this.renderer = null, this.mouse = null, this.eventData = null, this.interactionDOMElement = null, this.onPointerDown = null, this.processPointerDown = null, this.onPointerUp = null, this.processPointerUp = null, this.onPointerCancel = null, this.processPointerCancel = null, this.onPointerMove = null, this.processPointerMove = null, this.onPointerOut = null, this.processPointerOverOut = null, this.onPointerOver = null, this.search = null;
    }, t.extension = {
      name: "interaction",
      type: [
        _t.RendererPlugin,
        _t.CanvasRendererPlugin
      ]
    }, t;
  })(ir)
);
/*!
 * @pixi/extract - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/extract is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
var Qg = new vt(), t_ = 4, e_ = (
  /** @class */
  (function() {
    function i(t) {
      this.renderer = t;
    }
    return i.prototype.image = function(t, e, r) {
      var n = new Image();
      return n.src = this.base64(t, e, r), n;
    }, i.prototype.base64 = function(t, e, r) {
      return this.canvas(t).toDataURL(e, r);
    }, i.prototype.canvas = function(t, e) {
      var r = this._rawPixels(t, e), n = r.pixels, s = r.width, a = r.height, o = r.flipY, h = new nl(s, a, 1), l = h.context.getImageData(0, 0, s, a);
      if (i.arrayPostDivide(n, l.data), h.context.putImageData(l, 0, 0), o) {
        var u = new nl(h.width, h.height, 1);
        u.context.scale(1, -1), u.context.drawImage(h.canvas, 0, -a), h.destroy(), h = u;
      }
      return h.canvas;
    }, i.prototype.pixels = function(t, e) {
      var r = this._rawPixels(t, e).pixels;
      return i.arrayPostDivide(r, r), r;
    }, i.prototype._rawPixels = function(t, e) {
      var r = this.renderer, n, s = !1, a, o = !1;
      if (t)
        if (t instanceof Pr)
          a = t;
        else {
          var h = r.context.webGLVersion >= 2 ? r.multisample : St.NONE;
          if (a = this.renderer.generateTexture(t, { multisample: h }), h !== St.NONE) {
            var l = Pr.create({
              width: a.width,
              height: a.height
            });
            r.framebuffer.bind(a.framebuffer), r.framebuffer.blit(l.framebuffer), r.framebuffer.bind(null), a.destroy(!0), a = l;
          }
          o = !0;
        }
      a ? (n = a.baseTexture.resolution, e = e ?? a.frame, s = !1, r.renderTexture.bind(a)) : (n = r.resolution, e || (e = Qg, e.width = r.width, e.height = r.height), s = !0, r.renderTexture.bind(null));
      var u = Math.round(e.width * n), c = Math.round(e.height * n), f = new Uint8Array(t_ * u * c), p = r.gl;
      return p.readPixels(Math.round(e.x * n), Math.round(e.y * n), u, c, p.RGBA, p.UNSIGNED_BYTE, f), o && a.destroy(!0), { pixels: f, width: u, height: c, flipY: s };
    }, i.prototype.destroy = function() {
      this.renderer = null;
    }, i.arrayPostDivide = function(t, e) {
      for (var r = 0; r < t.length; r += 4) {
        var n = e[r + 3] = t[r + 3];
        n !== 0 ? (e[r] = Math.round(Math.min(t[r] * 255 / n, 255)), e[r + 1] = Math.round(Math.min(t[r + 1] * 255 / n, 255)), e[r + 2] = Math.round(Math.min(t[r + 2] * 255 / n, 255))) : (e[r] = t[r], e[r + 1] = t[r + 1], e[r + 2] = t[r + 2]);
      }
    }, i.extension = {
      name: "extract",
      type: _t.RendererPlugin
    }, i;
  })()
);
/*!
 * @pixi/loaders - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/loaders is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
var Ki = (
  /** @class */
  (function() {
    function i(t, e, r) {
      e === void 0 && (e = !1), this._fn = t, this._once = e, this._thisArg = r, this._next = this._prev = this._owner = null;
    }
    return i.prototype.detach = function() {
      return this._owner === null ? !1 : (this._owner.detach(this), !0);
    }, i;
  })()
);
function Tl(i, t) {
  return i._head ? (i._tail._next = t, t._prev = i._tail, i._tail = t) : (i._head = t, i._tail = t), t._owner = i, t;
}
var Xe = (
  /** @class */
  (function() {
    function i() {
      this._head = this._tail = void 0;
    }
    return i.prototype.handlers = function(t) {
      t === void 0 && (t = !1);
      var e = this._head;
      if (t)
        return !!e;
      for (var r = []; e; )
        r.push(e), e = e._next;
      return r;
    }, i.prototype.has = function(t) {
      if (!(t instanceof Ki))
        throw new Error("MiniSignal#has(): First arg must be a SignalBinding object.");
      return t._owner === this;
    }, i.prototype.dispatch = function() {
      for (var t = arguments, e = [], r = 0; r < arguments.length; r++)
        e[r] = t[r];
      var n = this._head;
      if (!n)
        return !1;
      for (; n; )
        n._once && this.detach(n), n._fn.apply(n._thisArg, e), n = n._next;
      return !0;
    }, i.prototype.add = function(t, e) {
      if (e === void 0 && (e = null), typeof t != "function")
        throw new Error("MiniSignal#add(): First arg must be a Function.");
      return Tl(this, new Ki(t, !1, e));
    }, i.prototype.once = function(t, e) {
      if (e === void 0 && (e = null), typeof t != "function")
        throw new Error("MiniSignal#once(): First arg must be a Function.");
      return Tl(this, new Ki(t, !0, e));
    }, i.prototype.detach = function(t) {
      if (!(t instanceof Ki))
        throw new Error("MiniSignal#detach(): First arg must be a SignalBinding object.");
      return t._owner !== this ? this : (t._prev && (t._prev._next = t._next), t._next && (t._next._prev = t._prev), t === this._head ? (this._head = t._next, t._next === null && (this._tail = null)) : t === this._tail && (this._tail = t._prev, this._tail._next = null), t._owner = null, this);
    }, i.prototype.detachAll = function() {
      var t = this._head;
      if (!t)
        return this;
      for (this._head = this._tail = null; t; )
        t._owner = null, t = t._next;
      return this;
    }, i;
  })()
);
function $u(i, t) {
  t = t || {};
  for (var e = {
    // eslint-disable-next-line max-len
    key: ["source", "protocol", "authority", "userInfo", "user", "password", "host", "port", "relative", "path", "directory", "file", "query", "anchor"],
    q: {
      name: "queryKey",
      parser: /(?:^|&)([^&=]*)=?([^&]*)/g
    },
    parser: {
      // eslint-disable-next-line max-len
      strict: /^(?:([^:\/?#]+):)?(?:\/\/((?:(([^:@]*)(?::([^:@]*))?)?@)?([^:\/?#]*)(?::(\d*))?))?((((?:[^?#\/]*\/)*)([^?#]*))(?:\?([^#]*))?(?:#(.*))?)/,
      // eslint-disable-next-line max-len
      loose: /^(?:(?![^:@]+:[^:@\/]*@)([^:\/?#.]+):)?(?:\/\/)?((?:(([^:@]*)(?::([^:@]*))?)?@)?([^:\/?#]*)(?::(\d*))?)(((\/(?:[^?#](?![^?#\/]*\.[^?#\/.]+(?:[?#]|$)))*\/?)?([^?#\/]*))(?:\?([^#]*))?(?:#(.*))?)/
    }
  }, r = e.parser[t.strictMode ? "strict" : "loose"].exec(i), n = {}, s = 14; s--; )
    n[e.key[s]] = r[s] || "";
  return n[e.q.name] = {}, n[e.key[12]].replace(e.q.parser, function(a, o, h) {
    o && (n[e.q.name][o] = h);
  }), n;
}
var sa, Ji = null, r_ = 0, El = 200, i_ = 204, n_ = 1223, s_ = 2;
function Sl() {
}
function wl(i, t, e) {
  t && t.indexOf(".") === 0 && (t = t.substring(1)), t && (i[t] = e);
}
function aa(i) {
  return i.toString().replace("object ", "");
}
var Ot = (
  /** @class */
  (function() {
    function i(t, e, r) {
      if (this._dequeue = Sl, this._onLoadBinding = null, this._elementTimer = 0, this._boundComplete = null, this._boundOnError = null, this._boundOnProgress = null, this._boundOnTimeout = null, this._boundXhrOnError = null, this._boundXhrOnTimeout = null, this._boundXhrOnAbort = null, this._boundXhrOnLoad = null, typeof t != "string" || typeof e != "string")
        throw new Error("Both name and url are required for constructing a resource.");
      r = r || {}, this._flags = 0, this._setFlag(i.STATUS_FLAGS.DATA_URL, e.indexOf("data:") === 0), this.name = t, this.url = e, this.extension = this._getExtension(), this.data = null, this.crossOrigin = r.crossOrigin === !0 ? "anonymous" : r.crossOrigin, this.timeout = r.timeout || 0, this.loadType = r.loadType || this._determineLoadType(), this.xhrType = r.xhrType, this.metadata = r.metadata || {}, this.error = null, this.xhr = null, this.children = [], this.type = i.TYPE.UNKNOWN, this.progressChunk = 0, this._dequeue = Sl, this._onLoadBinding = null, this._elementTimer = 0, this._boundComplete = this.complete.bind(this), this._boundOnError = this._onError.bind(this), this._boundOnProgress = this._onProgress.bind(this), this._boundOnTimeout = this._onTimeout.bind(this), this._boundXhrOnError = this._xhrOnError.bind(this), this._boundXhrOnTimeout = this._xhrOnTimeout.bind(this), this._boundXhrOnAbort = this._xhrOnAbort.bind(this), this._boundXhrOnLoad = this._xhrOnLoad.bind(this), this.onStart = new Xe(), this.onProgress = new Xe(), this.onComplete = new Xe(), this.onAfterMiddleware = new Xe();
    }
    return i.setExtensionLoadType = function(t, e) {
      wl(i._loadTypeMap, t, e);
    }, i.setExtensionXhrType = function(t, e) {
      wl(i._xhrTypeMap, t, e);
    }, Object.defineProperty(i.prototype, "isDataUrl", {
      /**
       * When the resource starts to load.
       * @memberof PIXI.LoaderResource
       * @callback OnStartSignal
       * @param {PIXI.Resource} resource - The resource that the event happened on.
       */
      /**
       * When the resource reports loading progress.
       * @memberof PIXI.LoaderResource
       * @callback OnProgressSignal
       * @param {PIXI.Resource} resource - The resource that the event happened on.
       * @param {number} percentage - The progress of the load in the range [0, 1].
       */
      /**
       * When the resource finishes loading.
       * @memberof PIXI.LoaderResource
       * @callback OnCompleteSignal
       * @param {PIXI.Resource} resource - The resource that the event happened on.
       */
      /**
       * @memberof PIXI.LoaderResource
       * @typedef {object} IMetadata
       * @property {HTMLImageElement|HTMLAudioElement|HTMLVideoElement} [loadElement=null] - The
       *      element to use for loading, instead of creating one.
       * @property {boolean} [skipSource=false] - Skips adding source(s) to the load element. This
       *      is useful if you want to pass in a `loadElement` that you already added load sources to.
       * @property {string|string[]} [mimeType] - The mime type to use for the source element
       *      of a video/audio elment. If the urls are an array, you can pass this as an array as well
       *      where each index is the mime type to use for the corresponding url index.
       */
      /**
       * Stores whether or not this url is a data url.
       * @readonly
       * @member {boolean}
       */
      get: function() {
        return this._hasFlag(i.STATUS_FLAGS.DATA_URL);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "isComplete", {
      /**
       * Describes if this resource has finished loading. Is true when the resource has completely
       * loaded.
       * @readonly
       * @member {boolean}
       */
      get: function() {
        return this._hasFlag(i.STATUS_FLAGS.COMPLETE);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "isLoading", {
      /**
       * Describes if this resource is currently loading. Is true when the resource starts loading,
       * and is false again when complete.
       * @readonly
       * @member {boolean}
       */
      get: function() {
        return this._hasFlag(i.STATUS_FLAGS.LOADING);
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.complete = function() {
      this._clearEvents(), this._finish();
    }, i.prototype.abort = function(t) {
      if (!this.error) {
        if (this.error = new Error(t), this._clearEvents(), this.xhr)
          this.xhr.abort();
        else if (this.xdr)
          this.xdr.abort();
        else if (this.data)
          if (this.data.src)
            this.data.src = i.EMPTY_GIF;
          else
            for (; this.data.firstChild; )
              this.data.removeChild(this.data.firstChild);
        this._finish();
      }
    }, i.prototype.load = function(t) {
      var e = this;
      if (!this.isLoading) {
        if (this.isComplete) {
          t && setTimeout(function() {
            return t(e);
          }, 1);
          return;
        } else t && this.onComplete.once(t);
        switch (this._setFlag(i.STATUS_FLAGS.LOADING, !0), this.onStart.dispatch(this), (this.crossOrigin === !1 || typeof this.crossOrigin != "string") && (this.crossOrigin = this._determineCrossOrigin(this.url)), this.loadType) {
          case i.LOAD_TYPE.IMAGE:
            this.type = i.TYPE.IMAGE, this._loadElement("image");
            break;
          case i.LOAD_TYPE.AUDIO:
            this.type = i.TYPE.AUDIO, this._loadSourceElement("audio");
            break;
          case i.LOAD_TYPE.VIDEO:
            this.type = i.TYPE.VIDEO, this._loadSourceElement("video");
            break;
          case i.LOAD_TYPE.XHR:
          /* falls through */
          default:
            typeof sa > "u" && (sa = !!(globalThis.XDomainRequest && !("withCredentials" in new XMLHttpRequest()))), sa && this.crossOrigin ? this._loadXdr() : this._loadXhr();
            break;
        }
      }
    }, i.prototype._hasFlag = function(t) {
      return (this._flags & t) !== 0;
    }, i.prototype._setFlag = function(t, e) {
      this._flags = e ? this._flags | t : this._flags & ~t;
    }, i.prototype._clearEvents = function() {
      clearTimeout(this._elementTimer), this.data && this.data.removeEventListener && (this.data.removeEventListener("error", this._boundOnError, !1), this.data.removeEventListener("load", this._boundComplete, !1), this.data.removeEventListener("progress", this._boundOnProgress, !1), this.data.removeEventListener("canplaythrough", this._boundComplete, !1)), this.xhr && (this.xhr.removeEventListener ? (this.xhr.removeEventListener("error", this._boundXhrOnError, !1), this.xhr.removeEventListener("timeout", this._boundXhrOnTimeout, !1), this.xhr.removeEventListener("abort", this._boundXhrOnAbort, !1), this.xhr.removeEventListener("progress", this._boundOnProgress, !1), this.xhr.removeEventListener("load", this._boundXhrOnLoad, !1)) : (this.xhr.onerror = null, this.xhr.ontimeout = null, this.xhr.onprogress = null, this.xhr.onload = null));
    }, i.prototype._finish = function() {
      if (this.isComplete)
        throw new Error("Complete called again for an already completed resource.");
      this._setFlag(i.STATUS_FLAGS.COMPLETE, !0), this._setFlag(i.STATUS_FLAGS.LOADING, !1), this.onComplete.dispatch(this);
    }, i.prototype._loadElement = function(t) {
      this.metadata.loadElement ? this.data = this.metadata.loadElement : t === "image" && typeof globalThis.Image < "u" ? this.data = new Image() : this.data = document.createElement(t), this.crossOrigin && (this.data.crossOrigin = this.crossOrigin), this.metadata.skipSource || (this.data.src = this.url), this.data.addEventListener("error", this._boundOnError, !1), this.data.addEventListener("load", this._boundComplete, !1), this.data.addEventListener("progress", this._boundOnProgress, !1), this.timeout && (this._elementTimer = setTimeout(this._boundOnTimeout, this.timeout));
    }, i.prototype._loadSourceElement = function(t) {
      if (this.metadata.loadElement ? this.data = this.metadata.loadElement : t === "audio" && typeof globalThis.Audio < "u" ? this.data = new Audio() : this.data = document.createElement(t), this.data === null) {
        this.abort("Unsupported element: " + t);
        return;
      }
      if (this.crossOrigin && (this.data.crossOrigin = this.crossOrigin), !this.metadata.skipSource)
        if (navigator.isCocoonJS)
          this.data.src = Array.isArray(this.url) ? this.url[0] : this.url;
        else if (Array.isArray(this.url))
          for (var e = this.metadata.mimeType, r = 0; r < this.url.length; ++r)
            this.data.appendChild(this._createSource(t, this.url[r], Array.isArray(e) ? e[r] : e));
        else {
          var e = this.metadata.mimeType;
          this.data.appendChild(this._createSource(t, this.url, Array.isArray(e) ? e[0] : e));
        }
      this.data.addEventListener("error", this._boundOnError, !1), this.data.addEventListener("load", this._boundComplete, !1), this.data.addEventListener("progress", this._boundOnProgress, !1), this.data.addEventListener("canplaythrough", this._boundComplete, !1), this.data.load(), this.timeout && (this._elementTimer = setTimeout(this._boundOnTimeout, this.timeout));
    }, i.prototype._loadXhr = function() {
      typeof this.xhrType != "string" && (this.xhrType = this._determineXhrType());
      var t = this.xhr = new XMLHttpRequest();
      this.crossOrigin === "use-credentials" && (t.withCredentials = !0), t.open("GET", this.url, !0), t.timeout = this.timeout, this.xhrType === i.XHR_RESPONSE_TYPE.JSON || this.xhrType === i.XHR_RESPONSE_TYPE.DOCUMENT ? t.responseType = i.XHR_RESPONSE_TYPE.TEXT : t.responseType = this.xhrType, t.addEventListener("error", this._boundXhrOnError, !1), t.addEventListener("timeout", this._boundXhrOnTimeout, !1), t.addEventListener("abort", this._boundXhrOnAbort, !1), t.addEventListener("progress", this._boundOnProgress, !1), t.addEventListener("load", this._boundXhrOnLoad, !1), t.send();
    }, i.prototype._loadXdr = function() {
      typeof this.xhrType != "string" && (this.xhrType = this._determineXhrType());
      var t = this.xhr = new globalThis.XDomainRequest();
      t.timeout = this.timeout || 5e3, t.onerror = this._boundXhrOnError, t.ontimeout = this._boundXhrOnTimeout, t.onprogress = this._boundOnProgress, t.onload = this._boundXhrOnLoad, t.open("GET", this.url, !0), setTimeout(function() {
        return t.send();
      }, 1);
    }, i.prototype._createSource = function(t, e, r) {
      r || (r = t + "/" + this._getExtension(e));
      var n = document.createElement("source");
      return n.src = e, n.type = r, n;
    }, i.prototype._onError = function(t) {
      this.abort("Failed to load element using: " + t.target.nodeName);
    }, i.prototype._onProgress = function(t) {
      t && t.lengthComputable && this.onProgress.dispatch(this, t.loaded / t.total);
    }, i.prototype._onTimeout = function() {
      this.abort("Load timed out.");
    }, i.prototype._xhrOnError = function() {
      var t = this.xhr;
      this.abort(aa(t) + " Request failed. Status: " + t.status + ', text: "' + t.statusText + '"');
    }, i.prototype._xhrOnTimeout = function() {
      var t = this.xhr;
      this.abort(aa(t) + " Request timed out.");
    }, i.prototype._xhrOnAbort = function() {
      var t = this.xhr;
      this.abort(aa(t) + " Request was aborted by the user.");
    }, i.prototype._xhrOnLoad = function() {
      var t = this.xhr, e = "", r = typeof t.status > "u" ? El : t.status;
      (t.responseType === "" || t.responseType === "text" || typeof t.responseType > "u") && (e = t.responseText), r === r_ && (e.length > 0 || t.responseType === i.XHR_RESPONSE_TYPE.BUFFER) ? r = El : r === n_ && (r = i_);
      var n = r / 100 | 0;
      if (n === s_)
        if (this.xhrType === i.XHR_RESPONSE_TYPE.TEXT)
          this.data = e, this.type = i.TYPE.TEXT;
        else if (this.xhrType === i.XHR_RESPONSE_TYPE.JSON)
          try {
            this.data = JSON.parse(e), this.type = i.TYPE.JSON;
          } catch (o) {
            this.abort("Error trying to parse loaded json: " + o);
            return;
          }
        else if (this.xhrType === i.XHR_RESPONSE_TYPE.DOCUMENT)
          try {
            if (globalThis.DOMParser) {
              var s = new DOMParser();
              this.data = s.parseFromString(e, "text/xml");
            } else {
              var a = document.createElement("div");
              a.innerHTML = e, this.data = a;
            }
            this.type = i.TYPE.XML;
          } catch (o) {
            this.abort("Error trying to parse loaded xml: " + o);
            return;
          }
        else
          this.data = t.response || e;
      else {
        this.abort("[" + t.status + "] " + t.statusText + ": " + t.responseURL);
        return;
      }
      this.complete();
    }, i.prototype._determineCrossOrigin = function(t, e) {
      if (t.indexOf("data:") === 0)
        return "";
      if (globalThis.origin !== globalThis.location.origin)
        return "anonymous";
      e = e || globalThis.location, Ji || (Ji = document.createElement("a")), Ji.href = t;
      var r = $u(Ji.href, { strictMode: !0 }), n = !r.port && e.port === "" || r.port === e.port, s = r.protocol ? r.protocol + ":" : "";
      return r.host !== e.hostname || !n || s !== e.protocol ? "anonymous" : "";
    }, i.prototype._determineXhrType = function() {
      return i._xhrTypeMap[this.extension] || i.XHR_RESPONSE_TYPE.TEXT;
    }, i.prototype._determineLoadType = function() {
      return i._loadTypeMap[this.extension] || i.LOAD_TYPE.XHR;
    }, i.prototype._getExtension = function(t) {
      t === void 0 && (t = this.url);
      var e = "";
      if (this.isDataUrl) {
        var r = t.indexOf("/");
        e = t.substring(r + 1, t.indexOf(";", r));
      } else {
        var n = t.indexOf("?"), s = t.indexOf("#"), a = Math.min(n > -1 ? n : t.length, s > -1 ? s : t.length);
        t = t.substring(0, a), e = t.substring(t.lastIndexOf(".") + 1);
      }
      return e.toLowerCase();
    }, i.prototype._getMimeFromXhrType = function(t) {
      switch (t) {
        case i.XHR_RESPONSE_TYPE.BUFFER:
          return "application/octet-binary";
        case i.XHR_RESPONSE_TYPE.BLOB:
          return "application/blob";
        case i.XHR_RESPONSE_TYPE.DOCUMENT:
          return "application/xml";
        case i.XHR_RESPONSE_TYPE.JSON:
          return "application/json";
        case i.XHR_RESPONSE_TYPE.DEFAULT:
        case i.XHR_RESPONSE_TYPE.TEXT:
        /* falls through */
        default:
          return "text/plain";
      }
    }, i;
  })()
);
(function(i) {
  (function(t) {
    t[t.NONE = 0] = "NONE", t[t.DATA_URL = 1] = "DATA_URL", t[t.COMPLETE = 2] = "COMPLETE", t[t.LOADING = 4] = "LOADING";
  })(i.STATUS_FLAGS || (i.STATUS_FLAGS = {})), (function(t) {
    t[t.UNKNOWN = 0] = "UNKNOWN", t[t.JSON = 1] = "JSON", t[t.XML = 2] = "XML", t[t.IMAGE = 3] = "IMAGE", t[t.AUDIO = 4] = "AUDIO", t[t.VIDEO = 5] = "VIDEO", t[t.TEXT = 6] = "TEXT";
  })(i.TYPE || (i.TYPE = {})), (function(t) {
    t[t.XHR = 1] = "XHR", t[t.IMAGE = 2] = "IMAGE", t[t.AUDIO = 3] = "AUDIO", t[t.VIDEO = 4] = "VIDEO";
  })(i.LOAD_TYPE || (i.LOAD_TYPE = {})), (function(t) {
    t.DEFAULT = "text", t.BUFFER = "arraybuffer", t.BLOB = "blob", t.DOCUMENT = "document", t.JSON = "json", t.TEXT = "text";
  })(i.XHR_RESPONSE_TYPE || (i.XHR_RESPONSE_TYPE = {})), i._loadTypeMap = {
    // images
    gif: i.LOAD_TYPE.IMAGE,
    png: i.LOAD_TYPE.IMAGE,
    bmp: i.LOAD_TYPE.IMAGE,
    jpg: i.LOAD_TYPE.IMAGE,
    jpeg: i.LOAD_TYPE.IMAGE,
    tif: i.LOAD_TYPE.IMAGE,
    tiff: i.LOAD_TYPE.IMAGE,
    webp: i.LOAD_TYPE.IMAGE,
    tga: i.LOAD_TYPE.IMAGE,
    avif: i.LOAD_TYPE.IMAGE,
    svg: i.LOAD_TYPE.IMAGE,
    "svg+xml": i.LOAD_TYPE.IMAGE,
    // audio
    mp3: i.LOAD_TYPE.AUDIO,
    ogg: i.LOAD_TYPE.AUDIO,
    wav: i.LOAD_TYPE.AUDIO,
    // videos
    mp4: i.LOAD_TYPE.VIDEO,
    webm: i.LOAD_TYPE.VIDEO
  }, i._xhrTypeMap = {
    // xml
    xhtml: i.XHR_RESPONSE_TYPE.DOCUMENT,
    html: i.XHR_RESPONSE_TYPE.DOCUMENT,
    htm: i.XHR_RESPONSE_TYPE.DOCUMENT,
    xml: i.XHR_RESPONSE_TYPE.DOCUMENT,
    tmx: i.XHR_RESPONSE_TYPE.DOCUMENT,
    svg: i.XHR_RESPONSE_TYPE.DOCUMENT,
    // This was added to handle Tiled Tileset XML, but .tsx is also a TypeScript React Component.
    // Since it is way less likely for people to be loading TypeScript files instead of Tiled files,
    // this should probably be fine.
    tsx: i.XHR_RESPONSE_TYPE.DOCUMENT,
    // images
    gif: i.XHR_RESPONSE_TYPE.BLOB,
    png: i.XHR_RESPONSE_TYPE.BLOB,
    bmp: i.XHR_RESPONSE_TYPE.BLOB,
    jpg: i.XHR_RESPONSE_TYPE.BLOB,
    jpeg: i.XHR_RESPONSE_TYPE.BLOB,
    tif: i.XHR_RESPONSE_TYPE.BLOB,
    tiff: i.XHR_RESPONSE_TYPE.BLOB,
    webp: i.XHR_RESPONSE_TYPE.BLOB,
    tga: i.XHR_RESPONSE_TYPE.BLOB,
    avif: i.XHR_RESPONSE_TYPE.BLOB,
    // json
    json: i.XHR_RESPONSE_TYPE.JSON,
    // text
    text: i.XHR_RESPONSE_TYPE.TEXT,
    txt: i.XHR_RESPONSE_TYPE.TEXT,
    // fonts
    ttf: i.XHR_RESPONSE_TYPE.BUFFER,
    otf: i.XHR_RESPONSE_TYPE.BUFFER
  }, i.EMPTY_GIF = "data:image/gif;base64,R0lGODlhAQABAIAAAP///wAAACH5BAEAAAAALAAAAAABAAEAAAICRAEAOw==";
})(Ot || (Ot = {}));
function hr() {
}
function a_(i) {
  return function() {
    for (var e = arguments, r = [], n = 0; n < arguments.length; n++)
      r[n] = e[n];
    if (i === null)
      throw new Error("Callback was already called.");
    var s = i;
    i = null, s.apply(this, r);
  };
}
var o_ = (
  /** @class */
  /* @__PURE__ */ (function() {
    function i(t, e) {
      this.data = t, this.callback = e;
    }
    return i;
  })()
), oa = (
  /** @class */
  (function() {
    function i(t, e) {
      var r = this;
      if (e === void 0 && (e = 1), this.workers = 0, this.saturated = hr, this.unsaturated = hr, this.empty = hr, this.drain = hr, this.error = hr, this.started = !1, this.paused = !1, this._tasks = [], this._insert = function(n, s, a) {
        if (a && typeof a != "function")
          throw new Error("task callback must be a function");
        if (r.started = !0, n == null && r.idle()) {
          setTimeout(function() {
            return r.drain();
          }, 1);
          return;
        }
        var o = new o_(n, typeof a == "function" ? a : hr);
        s ? r._tasks.unshift(o) : r._tasks.push(o), setTimeout(r.process, 1);
      }, this.process = function() {
        for (; !r.paused && r.workers < r.concurrency && r._tasks.length; ) {
          var n = r._tasks.shift();
          r._tasks.length === 0 && r.empty(), r.workers += 1, r.workers === r.concurrency && r.saturated(), r._worker(n.data, a_(r._next(n)));
        }
      }, this._worker = t, e === 0)
        throw new Error("Concurrency must not be zero");
      this.concurrency = e, this.buffer = e / 4;
    }
    return i.prototype._next = function(t) {
      var e = this;
      return function() {
        for (var r = arguments, n = [], s = 0; s < arguments.length; s++)
          n[s] = r[s];
        e.workers -= 1, t.callback.apply(t, n), n[0] != null && e.error(n[0], t.data), e.workers <= e.concurrency - e.buffer && e.unsaturated(), e.idle() && e.drain(), e.process();
      };
    }, i.prototype.push = function(t, e) {
      this._insert(t, !1, e);
    }, i.prototype.kill = function() {
      this.workers = 0, this.drain = hr, this.started = !1, this._tasks = [];
    }, i.prototype.unshift = function(t, e) {
      this._insert(t, !0, e);
    }, i.prototype.length = function() {
      return this._tasks.length;
    }, i.prototype.running = function() {
      return this.workers;
    }, i.prototype.idle = function() {
      return this._tasks.length + this.workers === 0;
    }, i.prototype.pause = function() {
      this.paused !== !0 && (this.paused = !0);
    }, i.prototype.resume = function() {
      if (this.paused !== !1) {
        this.paused = !1;
        for (var t = 1; t <= this.concurrency; t++)
          this.process();
      }
    }, i.eachSeries = function(t, e, r, n) {
      var s = 0, a = t.length;
      function o(h) {
        if (h || s === a) {
          r && r(h);
          return;
        }
        n ? setTimeout(function() {
          e(t[s++], o);
        }, 1) : e(t[s++], o);
      }
      o();
    }, i.queue = function(t, e) {
      return new i(t, e);
    }, i;
  })()
), ha = 100, h_ = /(#[\w-]+)?$/, Sn = (
  /** @class */
  (function() {
    function i(t, e) {
      var r = this;
      t === void 0 && (t = ""), e === void 0 && (e = 10), this.progress = 0, this.loading = !1, this.defaultQueryString = "", this._beforeMiddleware = [], this._afterMiddleware = [], this._resourcesParsing = [], this._boundLoadResource = function(h, l) {
        return r._loadResource(h, l);
      }, this.resources = {}, this.baseUrl = t, this._beforeMiddleware = [], this._afterMiddleware = [], this._resourcesParsing = [], this._boundLoadResource = function(h, l) {
        return r._loadResource(h, l);
      }, this._queue = oa.queue(this._boundLoadResource, e), this._queue.pause(), this.resources = {}, this.onProgress = new Xe(), this.onError = new Xe(), this.onLoad = new Xe(), this.onStart = new Xe(), this.onComplete = new Xe();
      for (var n = 0; n < i._plugins.length; ++n) {
        var s = i._plugins[n], a = s.pre, o = s.use;
        a && this.pre(a), o && this.use(o);
      }
      this._protected = !1;
    }
    return i.prototype._add = function(t, e, r, n) {
      if (this.loading && (!r || !r.parentResource))
        throw new Error("Cannot add resources while the loader is running.");
      if (this.resources[t])
        throw new Error('Resource named "' + t + '" already exists.');
      if (e = this._prepareUrl(e), this.resources[t] = new Ot(t, e, r), typeof n == "function" && this.resources[t].onAfterMiddleware.once(n), this.loading) {
        for (var s = r.parentResource, a = [], o = 0; o < s.children.length; ++o)
          s.children[o].isComplete || a.push(s.children[o]);
        var h = s.progressChunk * (a.length + 1), l = h / (a.length + 2);
        s.children.push(this.resources[t]), s.progressChunk = l;
        for (var o = 0; o < a.length; ++o)
          a[o].progressChunk = l;
        this.resources[t].progressChunk = l;
      }
      return this._queue.push(this.resources[t]), this;
    }, i.prototype.pre = function(t) {
      return this._beforeMiddleware.push(t), this;
    }, i.prototype.use = function(t) {
      return this._afterMiddleware.push(t), this;
    }, i.prototype.reset = function() {
      this.progress = 0, this.loading = !1, this._queue.kill(), this._queue.pause();
      for (var t in this.resources) {
        var e = this.resources[t];
        e._onLoadBinding && e._onLoadBinding.detach(), e.isLoading && e.abort("loader reset");
      }
      return this.resources = {}, this;
    }, i.prototype.load = function(t) {
      if (me("6.5.0", "@pixi/loaders is being replaced with @pixi/assets in the next major release."), typeof t == "function" && this.onComplete.once(t), this.loading)
        return this;
      if (this._queue.idle())
        this._onStart(), this._onComplete();
      else {
        for (var e = this._queue._tasks.length, r = ha / e, n = 0; n < this._queue._tasks.length; ++n)
          this._queue._tasks[n].data.progressChunk = r;
        this._onStart(), this._queue.resume();
      }
      return this;
    }, Object.defineProperty(i.prototype, "concurrency", {
      /**
       * The number of resources to load concurrently.
       * @default 10
       */
      get: function() {
        return this._queue.concurrency;
      },
      set: function(t) {
        this._queue.concurrency = t;
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype._prepareUrl = function(t) {
      var e = $u(t, { strictMode: !0 }), r;
      if (e.protocol || !e.path || t.indexOf("//") === 0 ? r = t : this.baseUrl.length && this.baseUrl.lastIndexOf("/") !== this.baseUrl.length - 1 && t.charAt(0) !== "/" ? r = this.baseUrl + "/" + t : r = this.baseUrl + t, this.defaultQueryString) {
        var n = h_.exec(r)[0];
        r = r.slice(0, r.length - n.length), r.indexOf("?") !== -1 ? r += "&" + this.defaultQueryString : r += "?" + this.defaultQueryString, r += n;
      }
      return r;
    }, i.prototype._loadResource = function(t, e) {
      var r = this;
      t._dequeue = e, oa.eachSeries(this._beforeMiddleware, function(n, s) {
        n.call(r, t, function() {
          s(t.isComplete ? {} : null);
        });
      }, function() {
        t.isComplete ? r._onLoad(t) : (t._onLoadBinding = t.onComplete.once(r._onLoad, r), t.load());
      }, !0);
    }, i.prototype._onStart = function() {
      this.progress = 0, this.loading = !0, this.onStart.dispatch(this);
    }, i.prototype._onComplete = function() {
      this.progress = ha, this.loading = !1, this.onComplete.dispatch(this, this.resources);
    }, i.prototype._onLoad = function(t) {
      var e = this;
      t._onLoadBinding = null, this._resourcesParsing.push(t), t._dequeue(), oa.eachSeries(this._afterMiddleware, function(r, n) {
        r.call(e, t, n);
      }, function() {
        t.onAfterMiddleware.dispatch(t), e.progress = Math.min(ha, e.progress + t.progressChunk), e.onProgress.dispatch(e, t), t.error ? e.onError.dispatch(t.error, e, t) : e.onLoad.dispatch(e, t), e._resourcesParsing.splice(e._resourcesParsing.indexOf(t), 1), e._queue.idle() && e._resourcesParsing.length === 0 && e._onComplete();
      }, !0);
    }, i.prototype.destroy = function() {
      this._protected || this.reset();
    }, Object.defineProperty(i, "shared", {
      /** A premade instance of the loader that can be used to load resources. */
      get: function() {
        var t = i._shared;
        return t || (t = new i(), t._protected = !0, i._shared = t), t;
      },
      enumerable: !1,
      configurable: !0
    }), i.registerPlugin = function(t) {
      return me("6.5.0", "Loader.registerPlugin() is deprecated, use extensions.add() instead."), Ye.add({
        type: _t.Loader,
        ref: t
      }), i;
    }, i._plugins = [], i;
  })()
);
Ye.handleByList(_t.Loader, Sn._plugins);
Sn.prototype.add = function(t, e, r, n) {
  if (Array.isArray(t)) {
    for (var s = 0; s < t.length; ++s)
      this.add(t[s]);
    return this;
  }
  if (typeof t == "object" && (r = t, n = e || r.callback || r.onComplete, e = r.url, t = r.name || r.key || r.url), typeof e != "string" && (n = r, r = e, e = t), typeof e != "string")
    throw new Error("No url passed to add resource to loader.");
  return typeof r == "function" && (n = r, r = null), this._add(t, e, r, n);
};
var l_ = (
  /** @class */
  (function() {
    function i() {
    }
    return i.init = function(t) {
      t = Object.assign({
        sharedLoader: !1
      }, t), this.loader = t.sharedLoader ? Sn.shared : new Sn();
    }, i.destroy = function() {
      this.loader && (this.loader.destroy(), this.loader = null);
    }, i.extension = _t.Application, i;
  })()
), u_ = (
  /** @class */
  (function() {
    function i() {
    }
    return i.add = function() {
      Ot.setExtensionLoadType("svg", Ot.LOAD_TYPE.XHR), Ot.setExtensionXhrType("svg", Ot.XHR_RESPONSE_TYPE.TEXT);
    }, i.use = function(t, e) {
      if (t.data && (t.type === Ot.TYPE.IMAGE || t.extension === "svg")) {
        var r = t.data, n = t.url, s = t.name, a = t.metadata;
        lt.fromLoader(r, n, s, a).then(function(o) {
          t.texture = o, e();
        }).catch(e);
      } else
        e();
    }, i.extension = _t.Loader, i;
  })()
), c_ = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=";
function f_(i) {
  for (var t = "", e = 0; e < i.length; ) {
    for (var r = [0, 0, 0], n = [0, 0, 0, 0], s = 0; s < r.length; ++s)
      e < i.length ? r[s] = i.charCodeAt(e++) & 255 : r[s] = 0;
    n[0] = r[0] >> 2, n[1] = (r[0] & 3) << 4 | r[1] >> 4, n[2] = (r[1] & 15) << 2 | r[2] >> 6, n[3] = r[2] & 63;
    var a = e - (i.length - 1);
    switch (a) {
      case 2:
        n[3] = 64, n[2] = 64;
        break;
      case 1:
        n[3] = 64;
        break;
    }
    for (var s = 0; s < n.length; ++s)
      t += c_.charAt(n[s]);
  }
  return t;
}
function d_(i, t) {
  if (!i.data) {
    t();
    return;
  }
  if (i.xhr && i.xhrType === Ot.XHR_RESPONSE_TYPE.BLOB) {
    if (!self.Blob || typeof i.data == "string") {
      var e = i.xhr.getResponseHeader("content-type");
      if (e && e.indexOf("image") === 0) {
        i.data = new Image(), i.data.src = "data:" + e + ";base64," + f_(i.xhr.responseText), i.type = Ot.TYPE.IMAGE, i.data.onload = function() {
          i.data.onload = null, t();
        };
        return;
      }
    } else if (i.data.type.indexOf("image") === 0) {
      var r = globalThis.URL || globalThis.webkitURL, n = r.createObjectURL(i.data);
      i.blob = i.data, i.data = new Image(), i.data.src = n, i.type = Ot.TYPE.IMAGE, i.data.onload = function() {
        r.revokeObjectURL(n), i.data.onload = null, t();
      };
      return;
    }
  }
  t();
}
var p_ = (
  /** @class */
  (function() {
    function i() {
    }
    return i.extension = _t.Loader, i.use = d_, i;
  })()
);
Ye.add(u_, p_);
/*!
 * @pixi/compressed-textures - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/compressed-textures is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
var gt, ft;
(function(i) {
  i[i.COMPRESSED_RGB_S3TC_DXT1_EXT = 33776] = "COMPRESSED_RGB_S3TC_DXT1_EXT", i[i.COMPRESSED_RGBA_S3TC_DXT1_EXT = 33777] = "COMPRESSED_RGBA_S3TC_DXT1_EXT", i[i.COMPRESSED_RGBA_S3TC_DXT3_EXT = 33778] = "COMPRESSED_RGBA_S3TC_DXT3_EXT", i[i.COMPRESSED_RGBA_S3TC_DXT5_EXT = 33779] = "COMPRESSED_RGBA_S3TC_DXT5_EXT", i[i.COMPRESSED_SRGB_ALPHA_S3TC_DXT1_EXT = 35917] = "COMPRESSED_SRGB_ALPHA_S3TC_DXT1_EXT", i[i.COMPRESSED_SRGB_ALPHA_S3TC_DXT3_EXT = 35918] = "COMPRESSED_SRGB_ALPHA_S3TC_DXT3_EXT", i[i.COMPRESSED_SRGB_ALPHA_S3TC_DXT5_EXT = 35919] = "COMPRESSED_SRGB_ALPHA_S3TC_DXT5_EXT", i[i.COMPRESSED_SRGB_S3TC_DXT1_EXT = 35916] = "COMPRESSED_SRGB_S3TC_DXT1_EXT", i[i.COMPRESSED_R11_EAC = 37488] = "COMPRESSED_R11_EAC", i[i.COMPRESSED_SIGNED_R11_EAC = 37489] = "COMPRESSED_SIGNED_R11_EAC", i[i.COMPRESSED_RG11_EAC = 37490] = "COMPRESSED_RG11_EAC", i[i.COMPRESSED_SIGNED_RG11_EAC = 37491] = "COMPRESSED_SIGNED_RG11_EAC", i[i.COMPRESSED_RGB8_ETC2 = 37492] = "COMPRESSED_RGB8_ETC2", i[i.COMPRESSED_RGBA8_ETC2_EAC = 37496] = "COMPRESSED_RGBA8_ETC2_EAC", i[i.COMPRESSED_SRGB8_ETC2 = 37493] = "COMPRESSED_SRGB8_ETC2", i[i.COMPRESSED_SRGB8_ALPHA8_ETC2_EAC = 37497] = "COMPRESSED_SRGB8_ALPHA8_ETC2_EAC", i[i.COMPRESSED_RGB8_PUNCHTHROUGH_ALPHA1_ETC2 = 37494] = "COMPRESSED_RGB8_PUNCHTHROUGH_ALPHA1_ETC2", i[i.COMPRESSED_SRGB8_PUNCHTHROUGH_ALPHA1_ETC2 = 37495] = "COMPRESSED_SRGB8_PUNCHTHROUGH_ALPHA1_ETC2", i[i.COMPRESSED_RGB_PVRTC_4BPPV1_IMG = 35840] = "COMPRESSED_RGB_PVRTC_4BPPV1_IMG", i[i.COMPRESSED_RGBA_PVRTC_4BPPV1_IMG = 35842] = "COMPRESSED_RGBA_PVRTC_4BPPV1_IMG", i[i.COMPRESSED_RGB_PVRTC_2BPPV1_IMG = 35841] = "COMPRESSED_RGB_PVRTC_2BPPV1_IMG", i[i.COMPRESSED_RGBA_PVRTC_2BPPV1_IMG = 35843] = "COMPRESSED_RGBA_PVRTC_2BPPV1_IMG", i[i.COMPRESSED_RGB_ETC1_WEBGL = 36196] = "COMPRESSED_RGB_ETC1_WEBGL", i[i.COMPRESSED_RGB_ATC_WEBGL = 35986] = "COMPRESSED_RGB_ATC_WEBGL", i[i.COMPRESSED_RGBA_ATC_EXPLICIT_ALPHA_WEBGL = 35986] = "COMPRESSED_RGBA_ATC_EXPLICIT_ALPHA_WEBGL", i[i.COMPRESSED_RGBA_ATC_INTERPOLATED_ALPHA_WEBGL = 34798] = "COMPRESSED_RGBA_ATC_INTERPOLATED_ALPHA_WEBGL", i[i.COMPRESSED_RGBA_ASTC_4x4_KHR = 37808] = "COMPRESSED_RGBA_ASTC_4x4_KHR";
})(ft || (ft = {}));
var wn = (gt = {}, // WEBGL_compressed_texture_s3tc
gt[ft.COMPRESSED_RGB_S3TC_DXT1_EXT] = 0.5, gt[ft.COMPRESSED_RGBA_S3TC_DXT1_EXT] = 0.5, gt[ft.COMPRESSED_RGBA_S3TC_DXT3_EXT] = 1, gt[ft.COMPRESSED_RGBA_S3TC_DXT5_EXT] = 1, // WEBGL_compressed_texture_s3tc
gt[ft.COMPRESSED_SRGB_S3TC_DXT1_EXT] = 0.5, gt[ft.COMPRESSED_SRGB_ALPHA_S3TC_DXT1_EXT] = 0.5, gt[ft.COMPRESSED_SRGB_ALPHA_S3TC_DXT3_EXT] = 1, gt[ft.COMPRESSED_SRGB_ALPHA_S3TC_DXT5_EXT] = 1, // WEBGL_compressed_texture_etc
gt[ft.COMPRESSED_R11_EAC] = 0.5, gt[ft.COMPRESSED_SIGNED_R11_EAC] = 0.5, gt[ft.COMPRESSED_RG11_EAC] = 1, gt[ft.COMPRESSED_SIGNED_RG11_EAC] = 1, gt[ft.COMPRESSED_RGB8_ETC2] = 0.5, gt[ft.COMPRESSED_RGBA8_ETC2_EAC] = 1, gt[ft.COMPRESSED_SRGB8_ETC2] = 0.5, gt[ft.COMPRESSED_SRGB8_ALPHA8_ETC2_EAC] = 1, gt[ft.COMPRESSED_RGB8_PUNCHTHROUGH_ALPHA1_ETC2] = 0.5, gt[ft.COMPRESSED_SRGB8_PUNCHTHROUGH_ALPHA1_ETC2] = 0.5, // WEBGL_compressed_texture_pvrtc
gt[ft.COMPRESSED_RGB_PVRTC_4BPPV1_IMG] = 0.5, gt[ft.COMPRESSED_RGBA_PVRTC_4BPPV1_IMG] = 0.5, gt[ft.COMPRESSED_RGB_PVRTC_2BPPV1_IMG] = 0.25, gt[ft.COMPRESSED_RGBA_PVRTC_2BPPV1_IMG] = 0.25, // WEBGL_compressed_texture_etc1
gt[ft.COMPRESSED_RGB_ETC1_WEBGL] = 0.5, // @see https://www.khronos.org/registry/OpenGL/extensions/AMD/AMD_compressed_ATC_texture.txt
// WEBGL_compressed_texture_atc
gt[ft.COMPRESSED_RGB_ATC_WEBGL] = 0.5, gt[ft.COMPRESSED_RGBA_ATC_EXPLICIT_ALPHA_WEBGL] = 1, gt[ft.COMPRESSED_RGBA_ATC_INTERPOLATED_ALPHA_WEBGL] = 1, // @see https://registry.khronos.org/OpenGL/extensions/KHR/KHR_texture_compression_astc_hdr.txt
// WEBGL_compressed_texture_astc
/* eslint-disable-next-line camelcase */
gt[ft.COMPRESSED_RGBA_ASTC_4x4_KHR] = 1, gt);
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Da = function(i, t) {
  return Da = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Da(i, t);
};
function Zu(i, t) {
  Da(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
function v_(i, t, e, r) {
  function n(s) {
    return s instanceof e ? s : new e(function(a) {
      a(s);
    });
  }
  return new (e || (e = Promise))(function(s, a) {
    function o(u) {
      try {
        l(r.next(u));
      } catch (c) {
        a(c);
      }
    }
    function h(u) {
      try {
        l(r.throw(u));
      } catch (c) {
        a(c);
      }
    }
    function l(u) {
      u.done ? s(u.value) : n(u.value).then(o, h);
    }
    l((r = r.apply(i, [])).next());
  });
}
function m_(i, t) {
  var e = { label: 0, sent: function() {
    if (s[0] & 1)
      throw s[1];
    return s[1];
  }, trys: [], ops: [] }, r, n, s, a;
  return a = { next: o(0), throw: o(1), return: o(2) }, typeof Symbol == "function" && (a[Symbol.iterator] = function() {
    return this;
  }), a;
  function o(l) {
    return function(u) {
      return h([l, u]);
    };
  }
  function h(l) {
    if (r)
      throw new TypeError("Generator is already executing.");
    for (; e; )
      try {
        if (r = 1, n && (s = l[0] & 2 ? n.return : l[0] ? n.throw || ((s = n.return) && s.call(n), 0) : n.next) && !(s = s.call(n, l[1])).done)
          return s;
        switch (n = 0, s && (l = [l[0] & 2, s.value]), l[0]) {
          case 0:
          case 1:
            s = l;
            break;
          case 4:
            return e.label++, { value: l[1], done: !1 };
          case 5:
            e.label++, n = l[1], l = [0];
            continue;
          case 7:
            l = e.ops.pop(), e.trys.pop();
            continue;
          default:
            if (s = e.trys, !(s = s.length > 0 && s[s.length - 1]) && (l[0] === 6 || l[0] === 2)) {
              e = 0;
              continue;
            }
            if (l[0] === 3 && (!s || l[1] > s[0] && l[1] < s[3])) {
              e.label = l[1];
              break;
            }
            if (l[0] === 6 && e.label < s[1]) {
              e.label = s[1], s = l;
              break;
            }
            if (s && e.label < s[2]) {
              e.label = s[2], e.ops.push(l);
              break;
            }
            s[2] && e.ops.pop(), e.trys.pop();
            continue;
        }
        l = t.call(i, e);
      } catch (u) {
        l = [6, u], n = 0;
      } finally {
        r = s = 0;
      }
    if (l[0] & 5)
      throw l[1];
    return { value: l[0] ? l[1] : void 0, done: !0 };
  }
}
var g_ = (
  /** @class */
  (function(i) {
    Zu(t, i);
    function t(e, r) {
      r === void 0 && (r = { width: 1, height: 1, autoLoad: !0 });
      var n = this, s, a;
      return typeof e == "string" ? (s = e, a = new Uint8Array()) : (s = null, a = e), n = i.call(this, a, r) || this, n.origin = s, n.buffer = a ? new Ra(a) : null, n.origin && r.autoLoad !== !1 && n.load(), a && a.length && (n.loaded = !0, n.onBlobLoaded(n.buffer.rawBinaryData)), n;
    }
    return t.prototype.onBlobLoaded = function(e) {
    }, t.prototype.load = function() {
      return v_(this, void 0, Promise, function() {
        var e, r, n;
        return m_(this, function(s) {
          switch (s.label) {
            case 0:
              return [4, fetch(this.origin)];
            case 1:
              return e = s.sent(), [4, e.blob()];
            case 2:
              return r = s.sent(), [4, r.arrayBuffer()];
            case 3:
              return n = s.sent(), this.data = new Uint32Array(n), this.buffer = new Ra(n), this.loaded = !0, this.onBlobLoaded(n), this.update(), [2, this];
          }
        });
      });
    }, t;
  })(Si)
), Fa = (
  /** @class */
  (function(i) {
    Zu(t, i);
    function t(e, r) {
      var n = i.call(this, e, r) || this;
      return n.format = r.format, n.levels = r.levels || 1, n._width = r.width, n._height = r.height, n._extension = t._formatToExtension(n.format), (r.levelBuffers || n.buffer) && (n._levelBuffers = r.levelBuffers || t._createLevelBuffers(
        e instanceof Uint8Array ? e : n.buffer.uint8View,
        n.format,
        n.levels,
        4,
        4,
        // PVRTC has 8x4 blocks in 2bpp mode
        n.width,
        n.height
      )), n;
    }
    return t.prototype.upload = function(e, r, n) {
      var s = e.gl, a = e.context.extensions[this._extension];
      if (!a)
        throw new Error(this._extension + " textures are not supported on the current machine");
      if (!this._levelBuffers)
        return !1;
      for (var o = 0, h = this.levels; o < h; o++) {
        var l = this._levelBuffers[o], u = l.levelID, c = l.levelWidth, f = l.levelHeight, p = l.levelBuffer;
        s.compressedTexImage2D(s.TEXTURE_2D, u, this.format, c, f, 0, p);
      }
      return !0;
    }, t.prototype.onBlobLoaded = function() {
      this._levelBuffers = t._createLevelBuffers(
        this.buffer.uint8View,
        this.format,
        this.levels,
        4,
        4,
        // PVRTC has 8x4 blocks in 2bpp mode
        this.width,
        this.height
      );
    }, t._formatToExtension = function(e) {
      if (e >= 33776 && e <= 33779)
        return "s3tc";
      if (e >= 37488 && e <= 37497)
        return "etc";
      if (e >= 35840 && e <= 35843)
        return "pvrtc";
      if (e >= 36196)
        return "etc1";
      if (e >= 35986 && e <= 34798)
        return "atc";
      throw new Error("Invalid (compressed) texture format given!");
    }, t._createLevelBuffers = function(e, r, n, s, a, o, h) {
      for (var l = new Array(n), u = e.byteOffset, c = o, f = h, p = c + s - 1 & ~(s - 1), v = f + a - 1 & ~(a - 1), m = p * v * wn[r], d = 0; d < n; d++)
        l[d] = {
          levelID: d,
          levelWidth: n > 1 ? c : p,
          levelHeight: n > 1 ? f : v,
          levelBuffer: new Uint8Array(e.buffer, u, m)
        }, u += m, c = c >> 1 || 1, f = f >> 1 || 1, p = c + s - 1 & ~(s - 1), v = f + a - 1 & ~(a - 1), m = p * v * wn[r];
      return l;
    }, t;
  })(g_)
), __ = (
  /** @class */
  (function() {
    function i() {
    }
    return i.use = function(t, e) {
      var r = t.data, n = this;
      if (t.type === Ot.TYPE.JSON && r && r.cacheID && r.textures) {
        for (var s = r.textures, a = void 0, o = void 0, h = 0, l = s.length; h < l; h++) {
          var u = s[h], c = u.src, f = u.format;
          if (f || (o = c), i.textureFormats[f]) {
            a = c;
            break;
          }
        }
        if (a = a || o, !a) {
          e(new Error("Cannot load compressed-textures in " + t.url + ", make sure you provide a fallback"));
          return;
        }
        if (a === t.url) {
          e(new Error("URL of compressed texture cannot be the same as the manifest's URL"));
          return;
        }
        var p = {
          crossOrigin: t.crossOrigin,
          metadata: t.metadata.imageMetadata,
          parentResource: t
        }, v = He.resolve(t.url.replace(n.baseUrl, ""), a), m = r.cacheID;
        n.add(m, v, p, function(d) {
          if (d.error) {
            e(d.error);
            return;
          }
          var x = d.texture, S = x === void 0 ? null : x, C = d.textures, D = C === void 0 ? {} : C;
          Object.assign(t, { texture: S, textures: D }), e();
        });
      } else
        e();
    }, Object.defineProperty(i, "textureExtensions", {
      /**  Map of available texture extensions. */
      get: function() {
        if (!i._textureExtensions) {
          var t = it.ADAPTER.createCanvas(), e = t.getContext("webgl");
          if (!e)
            return console.warn("WebGL not available for compressed textures. Silently failing."), {};
          var r = {
            s3tc: e.getExtension("WEBGL_compressed_texture_s3tc"),
            s3tc_sRGB: e.getExtension("WEBGL_compressed_texture_s3tc_srgb"),
            etc: e.getExtension("WEBGL_compressed_texture_etc"),
            etc1: e.getExtension("WEBGL_compressed_texture_etc1"),
            pvrtc: e.getExtension("WEBGL_compressed_texture_pvrtc") || e.getExtension("WEBKIT_WEBGL_compressed_texture_pvrtc"),
            atc: e.getExtension("WEBGL_compressed_texture_atc"),
            astc: e.getExtension("WEBGL_compressed_texture_astc")
          };
          i._textureExtensions = r;
        }
        return i._textureExtensions;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i, "textureFormats", {
      /** Map of available texture formats. */
      get: function() {
        if (!i._textureFormats) {
          var t = i.textureExtensions;
          i._textureFormats = {};
          for (var e in t) {
            var r = t[e];
            r && Object.assign(i._textureFormats, Object.getPrototypeOf(r));
          }
        }
        return i._textureFormats;
      },
      enumerable: !1,
      configurable: !0
    }), i.extension = _t.Loader, i;
  })()
);
function Ku(i, t, e) {
  var r = {
    textures: {},
    texture: null
  };
  if (!t)
    return r;
  var n = t.map(function(s) {
    return new lt(new pt(s, Object.assign({
      mipmap: ee.OFF,
      alphaMode: ge.NO_PREMULTIPLIED_ALPHA
    }, e)));
  });
  return n.forEach(function(s, a) {
    var o = s.baseTexture, h = i + "-" + (a + 1);
    pt.addToCache(o, h), lt.addToCache(s, h), a === 0 && (pt.addToCache(o, i), lt.addToCache(s, i), r.texture = s), r.textures[h] = s;
  }), r;
}
var ri, ce, la = 4, Qi = 124, y_ = 32, Pl = 20, x_ = 542327876, tn = {
  HEIGHT: 3,
  WIDTH: 4,
  MIPMAP_COUNT: 7,
  PIXEL_FORMAT: 19
}, b_ = {
  FOURCC: 2
}, en = {
  DXGI_FORMAT: 0,
  RESOURCE_DIMENSION: 1,
  MISC_FLAG: 2,
  ARRAY_SIZE: 3
}, de;
(function(i) {
  i[i.DXGI_FORMAT_UNKNOWN = 0] = "DXGI_FORMAT_UNKNOWN", i[i.DXGI_FORMAT_R32G32B32A32_TYPELESS = 1] = "DXGI_FORMAT_R32G32B32A32_TYPELESS", i[i.DXGI_FORMAT_R32G32B32A32_FLOAT = 2] = "DXGI_FORMAT_R32G32B32A32_FLOAT", i[i.DXGI_FORMAT_R32G32B32A32_UINT = 3] = "DXGI_FORMAT_R32G32B32A32_UINT", i[i.DXGI_FORMAT_R32G32B32A32_SINT = 4] = "DXGI_FORMAT_R32G32B32A32_SINT", i[i.DXGI_FORMAT_R32G32B32_TYPELESS = 5] = "DXGI_FORMAT_R32G32B32_TYPELESS", i[i.DXGI_FORMAT_R32G32B32_FLOAT = 6] = "DXGI_FORMAT_R32G32B32_FLOAT", i[i.DXGI_FORMAT_R32G32B32_UINT = 7] = "DXGI_FORMAT_R32G32B32_UINT", i[i.DXGI_FORMAT_R32G32B32_SINT = 8] = "DXGI_FORMAT_R32G32B32_SINT", i[i.DXGI_FORMAT_R16G16B16A16_TYPELESS = 9] = "DXGI_FORMAT_R16G16B16A16_TYPELESS", i[i.DXGI_FORMAT_R16G16B16A16_FLOAT = 10] = "DXGI_FORMAT_R16G16B16A16_FLOAT", i[i.DXGI_FORMAT_R16G16B16A16_UNORM = 11] = "DXGI_FORMAT_R16G16B16A16_UNORM", i[i.DXGI_FORMAT_R16G16B16A16_UINT = 12] = "DXGI_FORMAT_R16G16B16A16_UINT", i[i.DXGI_FORMAT_R16G16B16A16_SNORM = 13] = "DXGI_FORMAT_R16G16B16A16_SNORM", i[i.DXGI_FORMAT_R16G16B16A16_SINT = 14] = "DXGI_FORMAT_R16G16B16A16_SINT", i[i.DXGI_FORMAT_R32G32_TYPELESS = 15] = "DXGI_FORMAT_R32G32_TYPELESS", i[i.DXGI_FORMAT_R32G32_FLOAT = 16] = "DXGI_FORMAT_R32G32_FLOAT", i[i.DXGI_FORMAT_R32G32_UINT = 17] = "DXGI_FORMAT_R32G32_UINT", i[i.DXGI_FORMAT_R32G32_SINT = 18] = "DXGI_FORMAT_R32G32_SINT", i[i.DXGI_FORMAT_R32G8X24_TYPELESS = 19] = "DXGI_FORMAT_R32G8X24_TYPELESS", i[i.DXGI_FORMAT_D32_FLOAT_S8X24_UINT = 20] = "DXGI_FORMAT_D32_FLOAT_S8X24_UINT", i[i.DXGI_FORMAT_R32_FLOAT_X8X24_TYPELESS = 21] = "DXGI_FORMAT_R32_FLOAT_X8X24_TYPELESS", i[i.DXGI_FORMAT_X32_TYPELESS_G8X24_UINT = 22] = "DXGI_FORMAT_X32_TYPELESS_G8X24_UINT", i[i.DXGI_FORMAT_R10G10B10A2_TYPELESS = 23] = "DXGI_FORMAT_R10G10B10A2_TYPELESS", i[i.DXGI_FORMAT_R10G10B10A2_UNORM = 24] = "DXGI_FORMAT_R10G10B10A2_UNORM", i[i.DXGI_FORMAT_R10G10B10A2_UINT = 25] = "DXGI_FORMAT_R10G10B10A2_UINT", i[i.DXGI_FORMAT_R11G11B10_FLOAT = 26] = "DXGI_FORMAT_R11G11B10_FLOAT", i[i.DXGI_FORMAT_R8G8B8A8_TYPELESS = 27] = "DXGI_FORMAT_R8G8B8A8_TYPELESS", i[i.DXGI_FORMAT_R8G8B8A8_UNORM = 28] = "DXGI_FORMAT_R8G8B8A8_UNORM", i[i.DXGI_FORMAT_R8G8B8A8_UNORM_SRGB = 29] = "DXGI_FORMAT_R8G8B8A8_UNORM_SRGB", i[i.DXGI_FORMAT_R8G8B8A8_UINT = 30] = "DXGI_FORMAT_R8G8B8A8_UINT", i[i.DXGI_FORMAT_R8G8B8A8_SNORM = 31] = "DXGI_FORMAT_R8G8B8A8_SNORM", i[i.DXGI_FORMAT_R8G8B8A8_SINT = 32] = "DXGI_FORMAT_R8G8B8A8_SINT", i[i.DXGI_FORMAT_R16G16_TYPELESS = 33] = "DXGI_FORMAT_R16G16_TYPELESS", i[i.DXGI_FORMAT_R16G16_FLOAT = 34] = "DXGI_FORMAT_R16G16_FLOAT", i[i.DXGI_FORMAT_R16G16_UNORM = 35] = "DXGI_FORMAT_R16G16_UNORM", i[i.DXGI_FORMAT_R16G16_UINT = 36] = "DXGI_FORMAT_R16G16_UINT", i[i.DXGI_FORMAT_R16G16_SNORM = 37] = "DXGI_FORMAT_R16G16_SNORM", i[i.DXGI_FORMAT_R16G16_SINT = 38] = "DXGI_FORMAT_R16G16_SINT", i[i.DXGI_FORMAT_R32_TYPELESS = 39] = "DXGI_FORMAT_R32_TYPELESS", i[i.DXGI_FORMAT_D32_FLOAT = 40] = "DXGI_FORMAT_D32_FLOAT", i[i.DXGI_FORMAT_R32_FLOAT = 41] = "DXGI_FORMAT_R32_FLOAT", i[i.DXGI_FORMAT_R32_UINT = 42] = "DXGI_FORMAT_R32_UINT", i[i.DXGI_FORMAT_R32_SINT = 43] = "DXGI_FORMAT_R32_SINT", i[i.DXGI_FORMAT_R24G8_TYPELESS = 44] = "DXGI_FORMAT_R24G8_TYPELESS", i[i.DXGI_FORMAT_D24_UNORM_S8_UINT = 45] = "DXGI_FORMAT_D24_UNORM_S8_UINT", i[i.DXGI_FORMAT_R24_UNORM_X8_TYPELESS = 46] = "DXGI_FORMAT_R24_UNORM_X8_TYPELESS", i[i.DXGI_FORMAT_X24_TYPELESS_G8_UINT = 47] = "DXGI_FORMAT_X24_TYPELESS_G8_UINT", i[i.DXGI_FORMAT_R8G8_TYPELESS = 48] = "DXGI_FORMAT_R8G8_TYPELESS", i[i.DXGI_FORMAT_R8G8_UNORM = 49] = "DXGI_FORMAT_R8G8_UNORM", i[i.DXGI_FORMAT_R8G8_UINT = 50] = "DXGI_FORMAT_R8G8_UINT", i[i.DXGI_FORMAT_R8G8_SNORM = 51] = "DXGI_FORMAT_R8G8_SNORM", i[i.DXGI_FORMAT_R8G8_SINT = 52] = "DXGI_FORMAT_R8G8_SINT", i[i.DXGI_FORMAT_R16_TYPELESS = 53] = "DXGI_FORMAT_R16_TYPELESS", i[i.DXGI_FORMAT_R16_FLOAT = 54] = "DXGI_FORMAT_R16_FLOAT", i[i.DXGI_FORMAT_D16_UNORM = 55] = "DXGI_FORMAT_D16_UNORM", i[i.DXGI_FORMAT_R16_UNORM = 56] = "DXGI_FORMAT_R16_UNORM", i[i.DXGI_FORMAT_R16_UINT = 57] = "DXGI_FORMAT_R16_UINT", i[i.DXGI_FORMAT_R16_SNORM = 58] = "DXGI_FORMAT_R16_SNORM", i[i.DXGI_FORMAT_R16_SINT = 59] = "DXGI_FORMAT_R16_SINT", i[i.DXGI_FORMAT_R8_TYPELESS = 60] = "DXGI_FORMAT_R8_TYPELESS", i[i.DXGI_FORMAT_R8_UNORM = 61] = "DXGI_FORMAT_R8_UNORM", i[i.DXGI_FORMAT_R8_UINT = 62] = "DXGI_FORMAT_R8_UINT", i[i.DXGI_FORMAT_R8_SNORM = 63] = "DXGI_FORMAT_R8_SNORM", i[i.DXGI_FORMAT_R8_SINT = 64] = "DXGI_FORMAT_R8_SINT", i[i.DXGI_FORMAT_A8_UNORM = 65] = "DXGI_FORMAT_A8_UNORM", i[i.DXGI_FORMAT_R1_UNORM = 66] = "DXGI_FORMAT_R1_UNORM", i[i.DXGI_FORMAT_R9G9B9E5_SHAREDEXP = 67] = "DXGI_FORMAT_R9G9B9E5_SHAREDEXP", i[i.DXGI_FORMAT_R8G8_B8G8_UNORM = 68] = "DXGI_FORMAT_R8G8_B8G8_UNORM", i[i.DXGI_FORMAT_G8R8_G8B8_UNORM = 69] = "DXGI_FORMAT_G8R8_G8B8_UNORM", i[i.DXGI_FORMAT_BC1_TYPELESS = 70] = "DXGI_FORMAT_BC1_TYPELESS", i[i.DXGI_FORMAT_BC1_UNORM = 71] = "DXGI_FORMAT_BC1_UNORM", i[i.DXGI_FORMAT_BC1_UNORM_SRGB = 72] = "DXGI_FORMAT_BC1_UNORM_SRGB", i[i.DXGI_FORMAT_BC2_TYPELESS = 73] = "DXGI_FORMAT_BC2_TYPELESS", i[i.DXGI_FORMAT_BC2_UNORM = 74] = "DXGI_FORMAT_BC2_UNORM", i[i.DXGI_FORMAT_BC2_UNORM_SRGB = 75] = "DXGI_FORMAT_BC2_UNORM_SRGB", i[i.DXGI_FORMAT_BC3_TYPELESS = 76] = "DXGI_FORMAT_BC3_TYPELESS", i[i.DXGI_FORMAT_BC3_UNORM = 77] = "DXGI_FORMAT_BC3_UNORM", i[i.DXGI_FORMAT_BC3_UNORM_SRGB = 78] = "DXGI_FORMAT_BC3_UNORM_SRGB", i[i.DXGI_FORMAT_BC4_TYPELESS = 79] = "DXGI_FORMAT_BC4_TYPELESS", i[i.DXGI_FORMAT_BC4_UNORM = 80] = "DXGI_FORMAT_BC4_UNORM", i[i.DXGI_FORMAT_BC4_SNORM = 81] = "DXGI_FORMAT_BC4_SNORM", i[i.DXGI_FORMAT_BC5_TYPELESS = 82] = "DXGI_FORMAT_BC5_TYPELESS", i[i.DXGI_FORMAT_BC5_UNORM = 83] = "DXGI_FORMAT_BC5_UNORM", i[i.DXGI_FORMAT_BC5_SNORM = 84] = "DXGI_FORMAT_BC5_SNORM", i[i.DXGI_FORMAT_B5G6R5_UNORM = 85] = "DXGI_FORMAT_B5G6R5_UNORM", i[i.DXGI_FORMAT_B5G5R5A1_UNORM = 86] = "DXGI_FORMAT_B5G5R5A1_UNORM", i[i.DXGI_FORMAT_B8G8R8A8_UNORM = 87] = "DXGI_FORMAT_B8G8R8A8_UNORM", i[i.DXGI_FORMAT_B8G8R8X8_UNORM = 88] = "DXGI_FORMAT_B8G8R8X8_UNORM", i[i.DXGI_FORMAT_R10G10B10_XR_BIAS_A2_UNORM = 89] = "DXGI_FORMAT_R10G10B10_XR_BIAS_A2_UNORM", i[i.DXGI_FORMAT_B8G8R8A8_TYPELESS = 90] = "DXGI_FORMAT_B8G8R8A8_TYPELESS", i[i.DXGI_FORMAT_B8G8R8A8_UNORM_SRGB = 91] = "DXGI_FORMAT_B8G8R8A8_UNORM_SRGB", i[i.DXGI_FORMAT_B8G8R8X8_TYPELESS = 92] = "DXGI_FORMAT_B8G8R8X8_TYPELESS", i[i.DXGI_FORMAT_B8G8R8X8_UNORM_SRGB = 93] = "DXGI_FORMAT_B8G8R8X8_UNORM_SRGB", i[i.DXGI_FORMAT_BC6H_TYPELESS = 94] = "DXGI_FORMAT_BC6H_TYPELESS", i[i.DXGI_FORMAT_BC6H_UF16 = 95] = "DXGI_FORMAT_BC6H_UF16", i[i.DXGI_FORMAT_BC6H_SF16 = 96] = "DXGI_FORMAT_BC6H_SF16", i[i.DXGI_FORMAT_BC7_TYPELESS = 97] = "DXGI_FORMAT_BC7_TYPELESS", i[i.DXGI_FORMAT_BC7_UNORM = 98] = "DXGI_FORMAT_BC7_UNORM", i[i.DXGI_FORMAT_BC7_UNORM_SRGB = 99] = "DXGI_FORMAT_BC7_UNORM_SRGB", i[i.DXGI_FORMAT_AYUV = 100] = "DXGI_FORMAT_AYUV", i[i.DXGI_FORMAT_Y410 = 101] = "DXGI_FORMAT_Y410", i[i.DXGI_FORMAT_Y416 = 102] = "DXGI_FORMAT_Y416", i[i.DXGI_FORMAT_NV12 = 103] = "DXGI_FORMAT_NV12", i[i.DXGI_FORMAT_P010 = 104] = "DXGI_FORMAT_P010", i[i.DXGI_FORMAT_P016 = 105] = "DXGI_FORMAT_P016", i[i.DXGI_FORMAT_420_OPAQUE = 106] = "DXGI_FORMAT_420_OPAQUE", i[i.DXGI_FORMAT_YUY2 = 107] = "DXGI_FORMAT_YUY2", i[i.DXGI_FORMAT_Y210 = 108] = "DXGI_FORMAT_Y210", i[i.DXGI_FORMAT_Y216 = 109] = "DXGI_FORMAT_Y216", i[i.DXGI_FORMAT_NV11 = 110] = "DXGI_FORMAT_NV11", i[i.DXGI_FORMAT_AI44 = 111] = "DXGI_FORMAT_AI44", i[i.DXGI_FORMAT_IA44 = 112] = "DXGI_FORMAT_IA44", i[i.DXGI_FORMAT_P8 = 113] = "DXGI_FORMAT_P8", i[i.DXGI_FORMAT_A8P8 = 114] = "DXGI_FORMAT_A8P8", i[i.DXGI_FORMAT_B4G4R4A4_UNORM = 115] = "DXGI_FORMAT_B4G4R4A4_UNORM", i[i.DXGI_FORMAT_P208 = 116] = "DXGI_FORMAT_P208", i[i.DXGI_FORMAT_V208 = 117] = "DXGI_FORMAT_V208", i[i.DXGI_FORMAT_V408 = 118] = "DXGI_FORMAT_V408", i[i.DXGI_FORMAT_SAMPLER_FEEDBACK_MIN_MIP_OPAQUE = 119] = "DXGI_FORMAT_SAMPLER_FEEDBACK_MIN_MIP_OPAQUE", i[i.DXGI_FORMAT_SAMPLER_FEEDBACK_MIP_REGION_USED_OPAQUE = 120] = "DXGI_FORMAT_SAMPLER_FEEDBACK_MIP_REGION_USED_OPAQUE", i[i.DXGI_FORMAT_FORCE_UINT = 121] = "DXGI_FORMAT_FORCE_UINT";
})(de || (de = {}));
var La;
(function(i) {
  i[i.DDS_DIMENSION_TEXTURE1D = 2] = "DDS_DIMENSION_TEXTURE1D", i[i.DDS_DIMENSION_TEXTURE2D = 3] = "DDS_DIMENSION_TEXTURE2D", i[i.DDS_DIMENSION_TEXTURE3D = 6] = "DDS_DIMENSION_TEXTURE3D";
})(La || (La = {}));
var T_ = 1, E_ = 2, S_ = 4, w_ = 64, P_ = 512, M_ = 131072, C_ = 827611204, A_ = 861165636, I_ = 894720068, R_ = 808540228, O_ = 4, D_ = (ri = {}, ri[C_] = ft.COMPRESSED_RGBA_S3TC_DXT1_EXT, ri[A_] = ft.COMPRESSED_RGBA_S3TC_DXT3_EXT, ri[I_] = ft.COMPRESSED_RGBA_S3TC_DXT5_EXT, ri), F_ = (ce = {}, // WEBGL_compressed_texture_s3tc
ce[de.DXGI_FORMAT_BC1_TYPELESS] = ft.COMPRESSED_RGBA_S3TC_DXT1_EXT, ce[de.DXGI_FORMAT_BC1_UNORM] = ft.COMPRESSED_RGBA_S3TC_DXT1_EXT, ce[de.DXGI_FORMAT_BC2_TYPELESS] = ft.COMPRESSED_RGBA_S3TC_DXT3_EXT, ce[de.DXGI_FORMAT_BC2_UNORM] = ft.COMPRESSED_RGBA_S3TC_DXT3_EXT, ce[de.DXGI_FORMAT_BC3_TYPELESS] = ft.COMPRESSED_RGBA_S3TC_DXT5_EXT, ce[de.DXGI_FORMAT_BC3_UNORM] = ft.COMPRESSED_RGBA_S3TC_DXT5_EXT, // WEBGL_compressed_texture_s3tc_srgb
ce[de.DXGI_FORMAT_BC1_UNORM_SRGB] = ft.COMPRESSED_SRGB_ALPHA_S3TC_DXT1_EXT, ce[de.DXGI_FORMAT_BC2_UNORM_SRGB] = ft.COMPRESSED_SRGB_ALPHA_S3TC_DXT3_EXT, ce[de.DXGI_FORMAT_BC3_UNORM_SRGB] = ft.COMPRESSED_SRGB_ALPHA_S3TC_DXT5_EXT, ce);
function L_(i) {
  var t = new Uint32Array(i), e = t[0];
  if (e !== x_)
    throw new Error("Invalid DDS file magic word");
  var r = new Uint32Array(i, 0, Qi / Uint32Array.BYTES_PER_ELEMENT), n = r[tn.HEIGHT], s = r[tn.WIDTH], a = r[tn.MIPMAP_COUNT], o = new Uint32Array(i, tn.PIXEL_FORMAT * Uint32Array.BYTES_PER_ELEMENT, y_ / Uint32Array.BYTES_PER_ELEMENT), h = o[T_];
  if (h & S_) {
    var l = o[b_.FOURCC];
    if (l !== R_) {
      var u = D_[l], c = la + Qi, f = new Uint8Array(i, c), p = new Fa(f, {
        format: u,
        width: s,
        height: n,
        levels: a
        // CompressedTextureResource will separate the levelBuffers for us!
      });
      return [p];
    }
    var v = la + Qi, m = new Uint32Array(t.buffer, v, Pl / Uint32Array.BYTES_PER_ELEMENT), d = m[en.DXGI_FORMAT], x = m[en.RESOURCE_DIMENSION], S = m[en.MISC_FLAG], C = m[en.ARRAY_SIZE], D = F_[d];
    if (D === void 0)
      throw new Error("DDSParser cannot parse texture data with DXGI format " + d);
    if (S === O_)
      throw new Error("DDSParser does not support cubemap textures");
    if (x === La.DDS_DIMENSION_TEXTURE3D)
      throw new Error("DDSParser does not supported 3D texture data");
    var y = new Array(), b = la + Qi + Pl;
    if (C === 1)
      y.push(new Uint8Array(i, b));
    else {
      for (var g = wn[D], B = 0, R = s, L = n, U = 0; U < a; U++) {
        var N = Math.max(1, R + 3 & -4), G = Math.max(1, L + 3 & -4), z = N * G * g;
        B += z, R = R >>> 1, L = L >>> 1;
      }
      for (var X = b, U = 0; U < C; U++)
        y.push(new Uint8Array(i, X, B)), X += B;
    }
    return y.map(function(T) {
      return new Fa(T, {
        format: D,
        width: s,
        height: n,
        levels: a
      });
    });
  }
  throw h & w_ ? new Error("DDSParser does not support uncompressed texture data.") : h & P_ ? new Error("DDSParser does not supported YUV uncompressed texture data.") : h & M_ ? new Error("DDSParser does not support single-channel (lumninance) texture data!") : h & E_ ? new Error("DDSParser does not support single-channel (alpha) texture data!") : new Error("DDSParser failed to load a texture file due to an unknown reason!");
}
var We, Ue, ii, Ml = [171, 75, 84, 88, 32, 49, 49, 187, 13, 10, 26, 10], B_ = 67305985, fe = {
  ENDIANNESS: 12,
  GL_TYPE: 16,
  GL_FORMAT: 24,
  GL_INTERNAL_FORMAT: 28,
  PIXEL_WIDTH: 36,
  PIXEL_HEIGHT: 40,
  PIXEL_DEPTH: 44,
  NUMBER_OF_ARRAY_ELEMENTS: 48,
  NUMBER_OF_FACES: 52,
  NUMBER_OF_MIPMAP_LEVELS: 56,
  BYTES_OF_KEY_VALUE_DATA: 60
}, Ba = 64, Cl = (We = {}, We[ot.UNSIGNED_BYTE] = 1, We[ot.UNSIGNED_SHORT] = 2, We[ot.INT] = 4, We[ot.UNSIGNED_INT] = 4, We[ot.FLOAT] = 4, We[ot.HALF_FLOAT] = 8, We), N_ = (Ue = {}, Ue[K.RGBA] = 4, Ue[K.RGB] = 3, Ue[K.RG] = 2, Ue[K.RED] = 1, Ue[K.LUMINANCE] = 1, Ue[K.LUMINANCE_ALPHA] = 2, Ue[K.ALPHA] = 1, Ue), U_ = (ii = {}, ii[ot.UNSIGNED_SHORT_4_4_4_4] = 2, ii[ot.UNSIGNED_SHORT_5_5_5_1] = 2, ii[ot.UNSIGNED_SHORT_5_6_5] = 2, ii);
function k_(i, t, e) {
  e === void 0 && (e = !1);
  var r = new DataView(t);
  if (!G_(i, r))
    return null;
  var n = r.getUint32(fe.ENDIANNESS, !0) === B_, s = r.getUint32(fe.GL_TYPE, n), a = r.getUint32(fe.GL_FORMAT, n), o = r.getUint32(fe.GL_INTERNAL_FORMAT, n), h = r.getUint32(fe.PIXEL_WIDTH, n), l = r.getUint32(fe.PIXEL_HEIGHT, n) || 1, u = r.getUint32(fe.PIXEL_DEPTH, n) || 1, c = r.getUint32(fe.NUMBER_OF_ARRAY_ELEMENTS, n) || 1, f = r.getUint32(fe.NUMBER_OF_FACES, n), p = r.getUint32(fe.NUMBER_OF_MIPMAP_LEVELS, n), v = r.getUint32(fe.BYTES_OF_KEY_VALUE_DATA, n);
  if (l === 0 || u !== 1)
    throw new Error("Only 2D textures are supported");
  if (f !== 1)
    throw new Error("CubeTextures are not supported by KTXLoader yet!");
  if (c !== 1)
    throw new Error("WebGL does not support array textures");
  var m = 4, d = 4, x = h + 3 & -4, S = l + 3 & -4, C = new Array(c), D = h * l;
  s === 0 && (D = x * S);
  var y;
  if (s !== 0 ? Cl[s] ? y = Cl[s] * N_[a] : y = U_[s] : y = wn[o], y === void 0)
    throw new Error("Unable to resolve the pixel format stored in the *.ktx file!");
  for (var b = e ? V_(r, v, n) : null, g = D * y, B = g, R = h, L = l, U = x, N = S, G = Ba + v, z = 0; z < p; z++) {
    for (var X = r.getUint32(G, n), T = G + 4, M = 0; M < c; M++) {
      var P = C[M];
      P || (P = C[M] = new Array(p)), P[z] = {
        levelID: z,
        // don't align mipWidth when texture not compressed! (glType not zero)
        levelWidth: p > 1 || s !== 0 ? R : U,
        levelHeight: p > 1 || s !== 0 ? L : N,
        levelBuffer: new Uint8Array(t, T, B)
      }, T += B;
    }
    G += X + 4, G = G % 4 !== 0 ? G + 4 - G % 4 : G, R = R >> 1 || 1, L = L >> 1 || 1, U = R + m - 1 & -4, N = L + d - 1 & -4, B = U * N * y;
  }
  return s !== 0 ? {
    uncompressed: C.map(function(O) {
      var E = O[0].levelBuffer, _ = !1;
      return s === ot.FLOAT ? E = new Float32Array(O[0].levelBuffer.buffer, O[0].levelBuffer.byteOffset, O[0].levelBuffer.byteLength / 4) : s === ot.UNSIGNED_INT ? (_ = !0, E = new Uint32Array(O[0].levelBuffer.buffer, O[0].levelBuffer.byteOffset, O[0].levelBuffer.byteLength / 4)) : s === ot.INT && (_ = !0, E = new Int32Array(O[0].levelBuffer.buffer, O[0].levelBuffer.byteOffset, O[0].levelBuffer.byteLength / 4)), {
        resource: new Si(E, {
          width: O[0].levelWidth,
          height: O[0].levelHeight
        }),
        type: s,
        format: _ ? X_(a) : a
      };
    }),
    kvData: b
  } : {
    compressed: C.map(function(O) {
      return new Fa(null, {
        format: o,
        width: h,
        height: l,
        levels: p,
        levelBuffers: O
      });
    }),
    kvData: b
  };
}
function G_(i, t) {
  for (var e = 0; e < Ml.length; e++)
    if (t.getUint8(e) !== Ml[e])
      return console.error(i + " is not a valid *.ktx file!"), !1;
  return !0;
}
function X_(i) {
  switch (i) {
    case K.RGBA:
      return K.RGBA_INTEGER;
    case K.RGB:
      return K.RGB_INTEGER;
    case K.RG:
      return K.RG_INTEGER;
    case K.RED:
      return K.RED_INTEGER;
    default:
      return i;
  }
}
function V_(i, t, e) {
  for (var r = /* @__PURE__ */ new Map(), n = 0; n < t; ) {
    var s = i.getUint32(Ba + n, e), a = Ba + n + 4, o = 3 - (s + 3) % 4;
    if (s === 0 || s > t - n) {
      console.error("KTXLoader: keyAndValueByteSize out of bounds");
      break;
    }
    for (var h = 0; h < s && i.getUint8(a + h) !== 0; h++)
      ;
    if (h === -1) {
      console.error("KTXLoader: Failed to find null byte terminating kvData key");
      break;
    }
    var l = new TextDecoder().decode(new Uint8Array(i.buffer, a, h)), u = new DataView(i.buffer, a + h + 1, s - h - 1);
    r.set(l, u), n += 4 + s + o;
  }
  return r;
}
Ot.setExtensionXhrType("dds", Ot.XHR_RESPONSE_TYPE.BUFFER);
var H_ = (
  /** @class */
  (function() {
    function i() {
    }
    return i.use = function(t, e) {
      if (t.extension === "dds" && t.data)
        try {
          Object.assign(t, Ku(t.name || t.url, L_(t.data), t.metadata));
        } catch (r) {
          e(r);
          return;
        }
      e();
    }, i.extension = _t.Loader, i;
  })()
);
Ot.setExtensionXhrType("ktx", Ot.XHR_RESPONSE_TYPE.BUFFER);
var j_ = (
  /** @class */
  (function() {
    function i() {
    }
    return i.use = function(t, e) {
      if (t.extension === "ktx" && t.data)
        try {
          var r = t.name || t.url, n = k_(r, t.data, this.loadKeyValueData), s = n.compressed, a = n.uncompressed, o = n.kvData;
          if (s) {
            var h = Ku(r, s, t.metadata);
            if (o && h.textures)
              for (var l in h.textures)
                h.textures[l].baseTexture.ktxKeyValueData = o;
            Object.assign(t, h);
          } else if (a) {
            var u = {};
            a.forEach(function(c, f) {
              var p = new lt(new pt(c.resource, {
                mipmap: ee.OFF,
                alphaMode: ge.NO_PREMULTIPLIED_ALPHA,
                type: c.type,
                format: c.format
              })), v = r + "-" + (f + 1);
              o && (p.baseTexture.ktxKeyValueData = o), pt.addToCache(p.baseTexture, v), lt.addToCache(p, v), f === 0 && (u[r] = p, pt.addToCache(p.baseTexture, r), lt.addToCache(p, r)), u[v] = p;
            }), Object.assign(t, { textures: u });
          }
        } catch (c) {
          e(c);
          return;
        }
      e();
    }, i.extension = _t.Loader, i.loadKeyValueData = !1, i;
  })()
);
/*!
 * @pixi/particle-container - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/particle-container is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Na = function(i, t) {
  return Na = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Na(i, t);
};
function Ju(i, t) {
  Na(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
(function(i) {
  Ju(t, i);
  function t(e, r, n, s) {
    e === void 0 && (e = 1500), n === void 0 && (n = 16384), s === void 0 && (s = !1);
    var a = i.call(this) || this, o = 16384;
    return n > o && (n = o), a._properties = [!1, !0, !1, !1, !1], a._maxSize = e, a._batchSize = n, a._buffers = null, a._bufferUpdateIDs = [], a._updateID = 0, a.interactiveChildren = !1, a.blendMode = ht.NORMAL, a.autoResize = s, a.roundPixels = !0, a.baseTexture = null, a.setProperties(r), a._tint = 0, a.tintRgb = new Float32Array(4), a.tint = 16777215, a;
  }
  return t.prototype.setProperties = function(e) {
    e && (this._properties[0] = "vertices" in e || "scale" in e ? !!e.vertices || !!e.scale : this._properties[0], this._properties[1] = "position" in e ? !!e.position : this._properties[1], this._properties[2] = "rotation" in e ? !!e.rotation : this._properties[2], this._properties[3] = "uvs" in e ? !!e.uvs : this._properties[3], this._properties[4] = "tint" in e || "alpha" in e ? !!e.tint || !!e.alpha : this._properties[4]);
  }, t.prototype.updateTransform = function() {
    this.displayObjectUpdateTransform();
  }, Object.defineProperty(t.prototype, "tint", {
    /**
     * The tint applied to the container. This is a hex value.
     * A value of 0xFFFFFF will remove any tint effect.
     * IMPORTANT: This is a WebGL only feature and will be ignored by the canvas renderer.
     * @default 0xFFFFFF
     */
    get: function() {
      return this._tint;
    },
    set: function(e) {
      this._tint = e, Yr(e, this.tintRgb);
    },
    enumerable: !1,
    configurable: !0
  }), t.prototype.render = function(e) {
    var r = this;
    !this.visible || this.worldAlpha <= 0 || !this.children.length || !this.renderable || (this.baseTexture || (this.baseTexture = this.children[0]._texture.baseTexture, this.baseTexture.valid || this.baseTexture.once("update", function() {
      return r.onChildrenChange(0);
    })), e.batch.setObjectRenderer(e.plugins.particle), e.plugins.particle.render(this));
  }, t.prototype.onChildrenChange = function(e) {
    for (var r = Math.floor(e / this._batchSize); this._bufferUpdateIDs.length < r; )
      this._bufferUpdateIDs.push(0);
    this._bufferUpdateIDs[r] = ++this._updateID;
  }, t.prototype.dispose = function() {
    if (this._buffers) {
      for (var e = 0; e < this._buffers.length; ++e)
        this._buffers[e].destroy();
      this._buffers = null;
    }
  }, t.prototype.destroy = function(e) {
    i.prototype.destroy.call(this, e), this.dispose(), this._properties = null, this._buffers = null, this._bufferUpdateIDs = null;
  }, t;
})(_e);
var Al = (
  /** @class */
  (function() {
    function i(t, e, r) {
      this.geometry = new wi(), this.indexBuffer = null, this.size = r, this.dynamicProperties = [], this.staticProperties = [];
      for (var n = 0; n < t.length; ++n) {
        var s = t[n];
        s = {
          attributeName: s.attributeName,
          size: s.size,
          uploadFunction: s.uploadFunction,
          type: s.type || ot.FLOAT,
          offset: s.offset
        }, e[n] ? this.dynamicProperties.push(s) : this.staticProperties.push(s);
      }
      this.staticStride = 0, this.staticBuffer = null, this.staticData = null, this.staticDataUint32 = null, this.dynamicStride = 0, this.dynamicBuffer = null, this.dynamicData = null, this.dynamicDataUint32 = null, this._updateID = 0, this.initBuffers();
    }
    return i.prototype.initBuffers = function() {
      var t = this.geometry, e = 0;
      this.indexBuffer = new Bt(tm(this.size), !0, !0), t.addIndex(this.indexBuffer), this.dynamicStride = 0;
      for (var r = 0; r < this.dynamicProperties.length; ++r) {
        var n = this.dynamicProperties[r];
        n.offset = e, e += n.size, this.dynamicStride += n.size;
      }
      var s = new ArrayBuffer(this.size * this.dynamicStride * 4 * 4);
      this.dynamicData = new Float32Array(s), this.dynamicDataUint32 = new Uint32Array(s), this.dynamicBuffer = new Bt(this.dynamicData, !1, !1);
      var a = 0;
      this.staticStride = 0;
      for (var r = 0; r < this.staticProperties.length; ++r) {
        var n = this.staticProperties[r];
        n.offset = a, a += n.size, this.staticStride += n.size;
      }
      var o = new ArrayBuffer(this.size * this.staticStride * 4 * 4);
      this.staticData = new Float32Array(o), this.staticDataUint32 = new Uint32Array(o), this.staticBuffer = new Bt(this.staticData, !0, !1);
      for (var r = 0; r < this.dynamicProperties.length; ++r) {
        var n = this.dynamicProperties[r];
        t.addAttribute(n.attributeName, this.dynamicBuffer, 0, n.type === ot.UNSIGNED_BYTE, n.type, this.dynamicStride * 4, n.offset * 4);
      }
      for (var r = 0; r < this.staticProperties.length; ++r) {
        var n = this.staticProperties[r];
        t.addAttribute(n.attributeName, this.staticBuffer, 0, n.type === ot.UNSIGNED_BYTE, n.type, this.staticStride * 4, n.offset * 4);
      }
    }, i.prototype.uploadDynamic = function(t, e, r) {
      for (var n = 0; n < this.dynamicProperties.length; n++) {
        var s = this.dynamicProperties[n];
        s.uploadFunction(t, e, r, s.type === ot.UNSIGNED_BYTE ? this.dynamicDataUint32 : this.dynamicData, this.dynamicStride, s.offset);
      }
      this.dynamicBuffer._updateID++;
    }, i.prototype.uploadStatic = function(t, e, r) {
      for (var n = 0; n < this.staticProperties.length; n++) {
        var s = this.staticProperties[n];
        s.uploadFunction(t, e, r, s.type === ot.UNSIGNED_BYTE ? this.staticDataUint32 : this.staticData, this.staticStride, s.offset);
      }
      this.staticBuffer._updateID++;
    }, i.prototype.destroy = function() {
      this.indexBuffer = null, this.dynamicProperties = null, this.dynamicBuffer = null, this.dynamicData = null, this.dynamicDataUint32 = null, this.staticProperties = null, this.staticBuffer = null, this.staticData = null, this.staticDataUint32 = null, this.geometry.destroy();
    }, i;
  })()
), z_ = `varying vec2 vTextureCoord;
varying vec4 vColor;

uniform sampler2D uSampler;

void main(void){
    vec4 color = texture2D(uSampler, vTextureCoord) * vColor;
    gl_FragColor = color;
}`, Y_ = `attribute vec2 aVertexPosition;
attribute vec2 aTextureCoord;
attribute vec4 aColor;

attribute vec2 aPositionCoord;
attribute float aRotation;

uniform mat3 translationMatrix;
uniform vec4 uColor;

varying vec2 vTextureCoord;
varying vec4 vColor;

void main(void){
    float x = (aVertexPosition.x) * cos(aRotation) - (aVertexPosition.y) * sin(aRotation);
    float y = (aVertexPosition.x) * sin(aRotation) + (aVertexPosition.y) * cos(aRotation);

    vec2 v = vec2(x, y);
    v = v + aPositionCoord;

    gl_Position = vec4((translationMatrix * vec3(v, 1.0)).xy, 0.0, 1.0);

    vTextureCoord = aTextureCoord;
    vColor = aColor * uColor;
}
`, W_ = (
  /** @class */
  (function(i) {
    Ju(t, i);
    function t(e) {
      var r = i.call(this, e) || this;
      return r.shader = null, r.properties = null, r.tempMatrix = new At(), r.properties = [
        // verticesData
        {
          attributeName: "aVertexPosition",
          size: 2,
          uploadFunction: r.uploadVertices,
          offset: 0
        },
        // positionData
        {
          attributeName: "aPositionCoord",
          size: 2,
          uploadFunction: r.uploadPosition,
          offset: 0
        },
        // rotationData
        {
          attributeName: "aRotation",
          size: 1,
          uploadFunction: r.uploadRotation,
          offset: 0
        },
        // uvsData
        {
          attributeName: "aTextureCoord",
          size: 2,
          uploadFunction: r.uploadUvs,
          offset: 0
        },
        // tintData
        {
          attributeName: "aColor",
          size: 1,
          type: ot.UNSIGNED_BYTE,
          uploadFunction: r.uploadTint,
          offset: 0
        }
      ], r.shader = Je.from(Y_, z_, {}), r.state = Mr.for2d(), r;
    }
    return t.prototype.render = function(e) {
      var r = e.children, n = e._maxSize, s = e._batchSize, a = this.renderer, o = r.length;
      if (o !== 0) {
        o > n && !e.autoResize && (o = n);
        var h = e._buffers;
        h || (h = e._buffers = this.generateBuffers(e));
        var l = r[0]._texture.baseTexture, u = l.alphaMode > 0;
        this.state.blendMode = Cu(e.blendMode, u), a.state.set(this.state);
        var c = a.gl, f = e.worldTransform.copyTo(this.tempMatrix);
        f.prepend(a.globalUniforms.uniforms.projectionMatrix), this.shader.uniforms.translationMatrix = f.toArray(!0), this.shader.uniforms.uColor = Qv(e.tintRgb, e.worldAlpha, this.shader.uniforms.uColor, u), this.shader.uniforms.uSampler = l, this.renderer.shader.bind(this.shader);
        for (var p = !1, v = 0, m = 0; v < o; v += s, m += 1) {
          var d = o - v;
          d > s && (d = s), m >= h.length && h.push(this._generateOneMoreBuffer(e));
          var x = h[m];
          x.uploadDynamic(r, v, d);
          var S = e._bufferUpdateIDs[m] || 0;
          p = p || x._updateID < S, p && (x._updateID = e._updateID, x.uploadStatic(r, v, d)), a.geometry.bind(x.geometry), c.drawElements(c.TRIANGLES, d * 6, c.UNSIGNED_SHORT, 0);
        }
      }
    }, t.prototype.generateBuffers = function(e) {
      for (var r = [], n = e._maxSize, s = e._batchSize, a = e._properties, o = 0; o < n; o += s)
        r.push(new Al(this.properties, a, s));
      return r;
    }, t.prototype._generateOneMoreBuffer = function(e) {
      var r = e._batchSize, n = e._properties;
      return new Al(this.properties, n, r);
    }, t.prototype.uploadVertices = function(e, r, n, s, a, o) {
      for (var h = 0, l = 0, u = 0, c = 0, f = 0; f < n; ++f) {
        var p = e[r + f], v = p._texture, m = p.scale.x, d = p.scale.y, x = v.trim, S = v.orig;
        x ? (l = x.x - p.anchor.x * S.width, h = l + x.width, c = x.y - p.anchor.y * S.height, u = c + x.height) : (h = S.width * (1 - p.anchor.x), l = S.width * -p.anchor.x, u = S.height * (1 - p.anchor.y), c = S.height * -p.anchor.y), s[o] = l * m, s[o + 1] = c * d, s[o + a] = h * m, s[o + a + 1] = c * d, s[o + a * 2] = h * m, s[o + a * 2 + 1] = u * d, s[o + a * 3] = l * m, s[o + a * 3 + 1] = u * d, o += a * 4;
      }
    }, t.prototype.uploadPosition = function(e, r, n, s, a, o) {
      for (var h = 0; h < n; h++) {
        var l = e[r + h].position;
        s[o] = l.x, s[o + 1] = l.y, s[o + a] = l.x, s[o + a + 1] = l.y, s[o + a * 2] = l.x, s[o + a * 2 + 1] = l.y, s[o + a * 3] = l.x, s[o + a * 3 + 1] = l.y, o += a * 4;
      }
    }, t.prototype.uploadRotation = function(e, r, n, s, a, o) {
      for (var h = 0; h < n; h++) {
        var l = e[r + h].rotation;
        s[o] = l, s[o + a] = l, s[o + a * 2] = l, s[o + a * 3] = l, o += a * 4;
      }
    }, t.prototype.uploadUvs = function(e, r, n, s, a, o) {
      for (var h = 0; h < n; ++h) {
        var l = e[r + h]._texture._uvs;
        l ? (s[o] = l.x0, s[o + 1] = l.y0, s[o + a] = l.x1, s[o + a + 1] = l.y1, s[o + a * 2] = l.x2, s[o + a * 2 + 1] = l.y2, s[o + a * 3] = l.x3, s[o + a * 3 + 1] = l.y3, o += a * 4) : (s[o] = 0, s[o + 1] = 0, s[o + a] = 0, s[o + a + 1] = 0, s[o + a * 2] = 0, s[o + a * 2 + 1] = 0, s[o + a * 3] = 0, s[o + a * 3 + 1] = 0, o += a * 4);
      }
    }, t.prototype.uploadTint = function(e, r, n, s, a, o) {
      for (var h = 0; h < n; ++h) {
        var l = e[r + h], u = l._texture.baseTexture.alphaMode > 0, c = l.alpha, f = c < 1 && u ? uo(l._tintRGB, c) : l._tintRGB + (c * 255 << 24);
        s[o] = f, s[o + a] = f, s[o + a * 2] = f, s[o + a * 3] = f, o += a * 4;
      }
    }, t.prototype.destroy = function() {
      i.prototype.destroy.call(this), this.shader && (this.shader.destroy(), this.shader = null), this.tempMatrix = null;
    }, t.extension = {
      name: "particle",
      type: _t.RendererPlugin
    }, t;
  })(On)
);
/*!
 * @pixi/graphics - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/graphics is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
var Ve;
(function(i) {
  i.MITER = "miter", i.BEVEL = "bevel", i.ROUND = "round";
})(Ve || (Ve = {}));
var Ke;
(function(i) {
  i.BUTT = "butt", i.ROUND = "round", i.SQUARE = "square";
})(Ke || (Ke = {}));
var _i = {
  adaptive: !0,
  maxLength: 10,
  minSegments: 8,
  maxSegments: 2048,
  epsilon: 1e-4,
  _segmentsCount: function(i, t) {
    if (t === void 0 && (t = 20), !this.adaptive || !i || isNaN(i))
      return t;
    var e = Math.ceil(i / this.maxLength);
    return e < this.minSegments ? e = this.minSegments : e > this.maxSegments && (e = this.maxSegments), e;
  }
}, Qu = (
  /** @class */
  (function() {
    function i() {
      this.color = 16777215, this.alpha = 1, this.texture = lt.WHITE, this.matrix = null, this.visible = !1, this.reset();
    }
    return i.prototype.clone = function() {
      var t = new i();
      return t.color = this.color, t.alpha = this.alpha, t.texture = this.texture, t.matrix = this.matrix, t.visible = this.visible, t;
    }, i.prototype.reset = function() {
      this.color = 16777215, this.alpha = 1, this.texture = lt.WHITE, this.matrix = null, this.visible = !1;
    }, i.prototype.destroy = function() {
      this.texture = null, this.matrix = null;
    }, i;
  })()
);
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Ua = function(i, t) {
  return Ua = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Ua(i, t);
};
function vo(i, t) {
  Ua(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
function Il(i, t) {
  var e, r;
  t === void 0 && (t = !1);
  var n = i.length;
  if (!(n < 6)) {
    for (var s = 0, a = 0, o = i[n - 2], h = i[n - 1]; a < n; a += 2) {
      var l = i[a], u = i[a + 1];
      s += (l - o) * (u + h), o = l, h = u;
    }
    if (!t && s > 0 || t && s <= 0)
      for (var c = n / 2, a = c + c % 2; a < n; a += 2) {
        var f = n - a - 2, p = n - a - 1, v = a, m = a + 1;
        e = [i[v], i[f]], i[f] = e[0], i[v] = e[1], r = [i[m], i[p]], i[p] = r[0], i[m] = r[1];
      }
  }
}
var tc = {
  build: function(i) {
    i.points = i.shape.points.slice();
  },
  triangulate: function(i, t) {
    var e = i.points, r = i.holes, n = t.points, s = t.indices;
    if (e.length >= 6) {
      Il(e, !1);
      for (var a = [], o = 0; o < r.length; o++) {
        var h = r[o];
        Il(h.points, !0), a.push(e.length / 2), e = e.concat(h.points);
      }
      var l = pu(e, a, 2);
      if (!l)
        return;
      for (var u = n.length / 2, o = 0; o < l.length; o += 3)
        s.push(l[o] + u), s.push(l[o + 1] + u), s.push(l[o + 2] + u);
      for (var o = 0; o < e.length; o++)
        n.push(e[o]);
    }
  }
}, Pn = {
  build: function(i) {
    var t = i.points, e, r, n, s, a, o;
    if (i.type === kt.CIRC) {
      var h = i.shape;
      e = h.x, r = h.y, a = o = h.radius, n = s = 0;
    } else if (i.type === kt.ELIP) {
      var l = i.shape;
      e = l.x, r = l.y, a = l.width, o = l.height, n = s = 0;
    } else {
      var u = i.shape, c = u.width / 2, f = u.height / 2;
      e = u.x + c, r = u.y + f, a = o = Math.max(0, Math.min(u.radius, Math.min(c, f))), n = c - a, s = f - o;
    }
    if (!(a >= 0 && o >= 0 && n >= 0 && s >= 0)) {
      t.length = 0;
      return;
    }
    var p = Math.ceil(2.3 * Math.sqrt(a + o)), v = p * 8 + (n ? 4 : 0) + (s ? 4 : 0);
    if (t.length = v, v !== 0) {
      if (p === 0) {
        t.length = 8, t[0] = t[6] = e + n, t[1] = t[3] = r + s, t[2] = t[4] = e - n, t[5] = t[7] = r - s;
        return;
      }
      var m = 0, d = p * 4 + (n ? 2 : 0) + 2, x = d, S = v;
      {
        var C = n + a, D = s, y = e + C, b = e - C, g = r + D;
        if (t[m++] = y, t[m++] = g, t[--d] = g, t[--d] = b, s) {
          var B = r - D;
          t[x++] = b, t[x++] = B, t[--S] = B, t[--S] = y;
        }
      }
      for (var R = 1; R < p; R++) {
        var L = Math.PI / 2 * (R / p), C = n + Math.cos(L) * a, D = s + Math.sin(L) * o, y = e + C, b = e - C, g = r + D, B = r - D;
        t[m++] = y, t[m++] = g, t[--d] = g, t[--d] = b, t[x++] = b, t[x++] = B, t[--S] = B, t[--S] = y;
      }
      {
        var C = n, D = s + o, y = e + C, b = e - C, g = r + D, B = r - D;
        t[m++] = y, t[m++] = g, t[--S] = B, t[--S] = y, n && (t[m++] = b, t[m++] = g, t[--S] = B, t[--S] = b);
      }
    }
  },
  triangulate: function(i, t) {
    var e = i.points, r = t.points, n = t.indices;
    if (e.length !== 0) {
      var s = r.length / 2, a = s, o, h;
      if (i.type !== kt.RREC) {
        var l = i.shape;
        o = l.x, h = l.y;
      } else {
        var u = i.shape;
        o = u.x + u.width / 2, h = u.y + u.height / 2;
      }
      var c = i.matrix;
      r.push(i.matrix ? c.a * o + c.c * h + c.tx : o, i.matrix ? c.b * o + c.d * h + c.ty : h), s++, r.push(e[0], e[1]);
      for (var f = 2; f < e.length; f += 2)
        r.push(e[f], e[f + 1]), n.push(s++, a, s);
      n.push(a + 1, a, s);
    }
  }
}, q_ = {
  build: function(i) {
    var t = i.shape, e = t.x, r = t.y, n = t.width, s = t.height, a = i.points;
    a.length = 0, a.push(e, r, e + n, r, e + n, r + s, e, r + s);
  },
  triangulate: function(i, t) {
    var e = i.points, r = t.points, n = r.length / 2;
    r.push(e[0], e[1], e[2], e[3], e[6], e[7], e[4], e[5]), t.indices.push(n, n + 1, n + 2, n + 1, n + 2, n + 3);
  }
};
function Lr(i, t, e) {
  var r = t - i;
  return i + r * e;
}
function rn(i, t, e, r, n, s, a) {
  a === void 0 && (a = []);
  for (var o = 20, h = a, l = 0, u = 0, c = 0, f = 0, p = 0, v = 0, m = 0, d = 0; m <= o; ++m)
    d = m / o, l = Lr(i, e, d), u = Lr(t, r, d), c = Lr(e, n, d), f = Lr(r, s, d), p = Lr(l, c, d), v = Lr(u, f, d), !(m === 0 && h[h.length - 2] === p && h[h.length - 1] === v) && h.push(p, v);
  return h;
}
var $_ = {
  build: function(i) {
    if (Mn.nextRoundedRectBehavior) {
      Pn.build(i);
      return;
    }
    var t = i.shape, e = i.points, r = t.x, n = t.y, s = t.width, a = t.height, o = Math.max(0, Math.min(t.radius, Math.min(s, a) / 2));
    e.length = 0, o ? (rn(r, n + o, r, n, r + o, n, e), rn(r + s - o, n, r + s, n, r + s, n + o, e), rn(r + s, n + a - o, r + s, n + a, r + s - o, n + a, e), rn(r + o, n + a, r, n + a, r, n + a - o, e)) : e.push(r, n, r + s, n, r + s, n + a, r, n + a);
  },
  triangulate: function(i, t) {
    if (Mn.nextRoundedRectBehavior) {
      Pn.triangulate(i, t);
      return;
    }
    for (var e = i.points, r = t.points, n = t.indices, s = r.length / 2, a = pu(e, null, 2), o = 0, h = a.length; o < h; o += 3)
      n.push(a[o] + s), n.push(a[o + 1] + s), n.push(a[o + 2] + s);
    for (var o = 0, h = e.length; o < h; o++)
      r.push(e[o], e[++o]);
  }
};
function Rl(i, t, e, r, n, s, a, o) {
  var h = i - e * n, l = t - r * n, u = i + e * s, c = t + r * s, f, p;
  a ? (f = r, p = -e) : (f = -r, p = e);
  var v = h + f, m = l + p, d = u + f, x = c + p;
  return o.push(v, m), o.push(d, x), 2;
}
function lr(i, t, e, r, n, s, a, o) {
  var h = e - i, l = r - t, u = Math.atan2(h, l), c = Math.atan2(n - i, s - t);
  o && u < c ? u += Math.PI * 2 : !o && u > c && (c += Math.PI * 2);
  var f = u, p = c - u, v = Math.abs(p), m = Math.sqrt(h * h + l * l), d = (15 * v * Math.sqrt(m) / Math.PI >> 0) + 1, x = p / d;
  if (f += x, o) {
    a.push(i, t), a.push(e, r);
    for (var S = 1, C = f; S < d; S++, C += x)
      a.push(i, t), a.push(i + Math.sin(C) * m, t + Math.cos(C) * m);
    a.push(i, t), a.push(n, s);
  } else {
    a.push(e, r), a.push(i, t);
    for (var S = 1, C = f; S < d; S++, C += x)
      a.push(i + Math.sin(C) * m, t + Math.cos(C) * m), a.push(i, t);
    a.push(n, s), a.push(i, t);
  }
  return d * 2;
}
function Z_(i, t) {
  var e = i.shape, r = i.points || e.points.slice(), n = t.closePointEps;
  if (r.length !== 0) {
    var s = i.lineStyle, a = new bt(r[0], r[1]), o = new bt(r[r.length - 2], r[r.length - 1]), h = e.type !== kt.POLY || e.closeStroke, l = Math.abs(a.x - o.x) < n && Math.abs(a.y - o.y) < n;
    if (h) {
      r = r.slice(), l && (r.pop(), r.pop(), o.set(r[r.length - 2], r[r.length - 1]));
      var u = (a.x + o.x) * 0.5, c = (o.y + a.y) * 0.5;
      r.unshift(u, c), r.push(u, c);
    }
    var f = t.points, p = r.length / 2, v = r.length, m = f.length / 2, d = s.width / 2, x = d * d, S = s.miterLimit * s.miterLimit, C = r[0], D = r[1], y = r[2], b = r[3], g = 0, B = 0, R = -(D - b), L = C - y, U = 0, N = 0, G = Math.sqrt(R * R + L * L);
    R /= G, L /= G, R *= d, L *= d;
    var z = s.alignment, X = (1 - z) * 2, T = z * 2;
    h || (s.cap === Ke.ROUND ? v += lr(C - R * (X - T) * 0.5, D - L * (X - T) * 0.5, C - R * X, D - L * X, C + R * T, D + L * T, f, !0) + 2 : s.cap === Ke.SQUARE && (v += Rl(C, D, R, L, X, T, !0, f))), f.push(C - R * X, D - L * X), f.push(C + R * T, D + L * T);
    for (var M = 1; M < p - 1; ++M) {
      C = r[(M - 1) * 2], D = r[(M - 1) * 2 + 1], y = r[M * 2], b = r[M * 2 + 1], g = r[(M + 1) * 2], B = r[(M + 1) * 2 + 1], R = -(D - b), L = C - y, G = Math.sqrt(R * R + L * L), R /= G, L /= G, R *= d, L *= d, U = -(b - B), N = y - g, G = Math.sqrt(U * U + N * N), U /= G, N /= G, U *= d, N *= d;
      var P = y - C, O = D - b, E = y - g, _ = B - b, A = P * E + O * _, w = O * E - _ * P, k = w < 0;
      if (Math.abs(w) < 1e-3 * Math.abs(A)) {
        f.push(y - R * X, b - L * X), f.push(y + R * T, b + L * T), A >= 0 && (s.join === Ve.ROUND ? v += lr(y, b, y - R * X, b - L * X, y - U * X, b - N * X, f, !1) + 4 : v += 2, f.push(y - U * T, b - N * T), f.push(y + U * X, b + N * X));
        continue;
      }
      var V = (-R + C) * (-L + b) - (-R + y) * (-L + D), Y = (-U + g) * (-N + b) - (-U + y) * (-N + B), W = (P * Y - E * V) / w, $ = (_ * V - O * Y) / w, J = (W - y) * (W - y) + ($ - b) * ($ - b), j = y + (W - y) * X, Q = b + ($ - b) * X, tt = y - (W - y) * T, q = b - ($ - b) * T, Z = Math.min(P * P + O * O, E * E + _ * _), et = k ? X : T, rt = Z + et * et * x, st = J <= rt;
      st ? s.join === Ve.BEVEL || J / x > S ? (k ? (f.push(j, Q), f.push(y + R * T, b + L * T), f.push(j, Q), f.push(y + U * T, b + N * T)) : (f.push(y - R * X, b - L * X), f.push(tt, q), f.push(y - U * X, b - N * X), f.push(tt, q)), v += 2) : s.join === Ve.ROUND ? k ? (f.push(j, Q), f.push(y + R * T, b + L * T), v += lr(y, b, y + R * T, b + L * T, y + U * T, b + N * T, f, !0) + 4, f.push(j, Q), f.push(y + U * T, b + N * T)) : (f.push(y - R * X, b - L * X), f.push(tt, q), v += lr(y, b, y - R * X, b - L * X, y - U * X, b - N * X, f, !1) + 4, f.push(y - U * X, b - N * X), f.push(tt, q)) : (f.push(j, Q), f.push(tt, q)) : (f.push(y - R * X, b - L * X), f.push(y + R * T, b + L * T), s.join === Ve.ROUND ? k ? v += lr(y, b, y + R * T, b + L * T, y + U * T, b + N * T, f, !0) + 2 : v += lr(y, b, y - R * X, b - L * X, y - U * X, b - N * X, f, !1) + 2 : s.join === Ve.MITER && J / x <= S && (k ? (f.push(tt, q), f.push(tt, q)) : (f.push(j, Q), f.push(j, Q)), v += 2), f.push(y - U * X, b - N * X), f.push(y + U * T, b + N * T), v += 2);
    }
    C = r[(p - 2) * 2], D = r[(p - 2) * 2 + 1], y = r[(p - 1) * 2], b = r[(p - 1) * 2 + 1], R = -(D - b), L = C - y, G = Math.sqrt(R * R + L * L), R /= G, L /= G, R *= d, L *= d, f.push(y - R * X, b - L * X), f.push(y + R * T, b + L * T), h || (s.cap === Ke.ROUND ? v += lr(y - R * (X - T) * 0.5, b - L * (X - T) * 0.5, y - R * X, b - L * X, y + R * T, b + L * T, f, !1) + 2 : s.cap === Ke.SQUARE && (v += Rl(y, b, R, L, X, T, !1, f)));
    for (var wt = t.indices, qt = _i.epsilon * _i.epsilon, M = m; M < v + m - 2; ++M)
      C = f[M * 2], D = f[M * 2 + 1], y = f[(M + 1) * 2], b = f[(M + 1) * 2 + 1], g = f[(M + 2) * 2], B = f[(M + 2) * 2 + 1], !(Math.abs(C * (b - B) + y * (B - D) + g * (D - b)) < qt) && wt.push(M, M + 1, M + 2);
  }
}
function K_(i, t) {
  var e = 0, r = i.shape, n = i.points || r.points, s = r.type !== kt.POLY || r.closeStroke;
  if (n.length !== 0) {
    var a = t.points, o = t.indices, h = n.length / 2, l = a.length / 2, u = l;
    for (a.push(n[0], n[1]), e = 1; e < h; e++)
      a.push(n[e * 2], n[e * 2 + 1]), o.push(u, u + 1), u++;
    s && o.push(u, l);
  }
}
function Ol(i, t) {
  i.lineStyle.native ? K_(i, t) : Z_(i, t);
}
var Dl = (
  /** @class */
  (function() {
    function i() {
    }
    return i.curveTo = function(t, e, r, n, s, a) {
      var o = a[a.length - 2], h = a[a.length - 1], l = h - e, u = o - t, c = n - e, f = r - t, p = Math.abs(l * f - u * c);
      if (p < 1e-8 || s === 0)
        return (a[a.length - 2] !== t || a[a.length - 1] !== e) && a.push(t, e), null;
      var v = l * l + u * u, m = c * c + f * f, d = l * c + u * f, x = s * Math.sqrt(v) / p, S = s * Math.sqrt(m) / p, C = x * d / v, D = S * d / m, y = x * f + S * u, b = x * c + S * l, g = u * (S + C), B = l * (S + C), R = f * (x + D), L = c * (x + D), U = Math.atan2(B - b, g - y), N = Math.atan2(L - b, R - y);
      return {
        cx: y + t,
        cy: b + e,
        radius: s,
        startAngle: U,
        endAngle: N,
        anticlockwise: u * c > f * l
      };
    }, i.arc = function(t, e, r, n, s, a, o, h, l) {
      for (var u = o - a, c = _i._segmentsCount(Math.abs(u) * s, Math.ceil(Math.abs(u) / Tn) * 40), f = u / (c * 2), p = f * 2, v = Math.cos(f), m = Math.sin(f), d = c - 1, x = d % 1 / d, S = 0; S <= d; ++S) {
        var C = S + x * S, D = f + a + p * C, y = Math.cos(D), b = -Math.sin(D);
        l.push((v * y + m * b) * s + r, (v * -b + m * y) * s + n);
      }
    }, i;
  })()
), J_ = (
  /** @class */
  (function() {
    function i() {
    }
    return i.curveLength = function(t, e, r, n, s, a, o, h) {
      for (var l = 10, u = 0, c = 0, f = 0, p = 0, v = 0, m = 0, d = 0, x = 0, S = 0, C = 0, D = 0, y = t, b = e, g = 1; g <= l; ++g)
        c = g / l, f = c * c, p = f * c, v = 1 - c, m = v * v, d = m * v, x = d * t + 3 * m * c * r + 3 * v * f * s + p * o, S = d * e + 3 * m * c * n + 3 * v * f * a + p * h, C = y - x, D = b - S, y = x, b = S, u += Math.sqrt(C * C + D * D);
      return u;
    }, i.curveTo = function(t, e, r, n, s, a, o) {
      var h = o[o.length - 2], l = o[o.length - 1];
      o.length -= 2;
      var u = _i._segmentsCount(i.curveLength(h, l, t, e, r, n, s, a)), c = 0, f = 0, p = 0, v = 0, m = 0;
      o.push(h, l);
      for (var d = 1, x = 0; d <= u; ++d)
        x = d / u, c = 1 - x, f = c * c, p = f * c, v = x * x, m = v * x, o.push(p * h + 3 * f * x * t + 3 * c * v * r + m * s, p * l + 3 * f * x * e + 3 * c * v * n + m * a);
    }, i;
  })()
), Q_ = (
  /** @class */
  (function() {
    function i() {
    }
    return i.curveLength = function(t, e, r, n, s, a) {
      var o = t - 2 * r + s, h = e - 2 * n + a, l = 2 * r - 2 * t, u = 2 * n - 2 * e, c = 4 * (o * o + h * h), f = 4 * (o * l + h * u), p = l * l + u * u, v = 2 * Math.sqrt(c + f + p), m = Math.sqrt(c), d = 2 * c * m, x = 2 * Math.sqrt(p), S = f / m;
      return (d * v + m * f * (v - x) + (4 * p * c - f * f) * Math.log((2 * m + S + v) / (S + x))) / (4 * d);
    }, i.curveTo = function(t, e, r, n, s) {
      for (var a = s[s.length - 2], o = s[s.length - 1], h = _i._segmentsCount(i.curveLength(a, o, t, e, r, n)), l = 0, u = 0, c = 1; c <= h; ++c) {
        var f = c / h;
        l = a + (t - a) * f, u = o + (e - o) * f, s.push(l + (t + (r - t) * f - l) * f, u + (e + (n - e) * f - u) * f);
      }
    }, i;
  })()
), ty = (
  /** @class */
  (function() {
    function i() {
      this.reset();
    }
    return i.prototype.begin = function(t, e, r) {
      this.reset(), this.style = t, this.start = e, this.attribStart = r;
    }, i.prototype.end = function(t, e) {
      this.attribSize = e - this.attribStart, this.size = t - this.start;
    }, i.prototype.reset = function() {
      this.style = null, this.size = 0, this.start = 0, this.attribStart = 0, this.attribSize = 0;
    }, i;
  })()
), ur, ua = (ur = {}, ur[kt.POLY] = tc, ur[kt.CIRC] = Pn, ur[kt.ELIP] = Pn, ur[kt.RECT] = q_, ur[kt.RREC] = $_, ur), Fl = [], nn = [], Ll = (
  /** @class */
  (function() {
    function i(t, e, r, n) {
      e === void 0 && (e = null), r === void 0 && (r = null), n === void 0 && (n = null), this.points = [], this.holes = [], this.shape = t, this.lineStyle = r, this.fillStyle = e, this.matrix = n, this.type = t.type;
    }
    return i.prototype.clone = function() {
      return new i(this.shape, this.fillStyle, this.lineStyle, this.matrix);
    }, i.prototype.destroy = function() {
      this.shape = null, this.holes.length = 0, this.holes = null, this.points.length = 0, this.points = null, this.lineStyle = null, this.fillStyle = null;
    }, i;
  })()
), Br = new bt(), ey = (
  /** @class */
  (function(i) {
    vo(t, i);
    function t() {
      var e = i.call(this) || this;
      return e.closePointEps = 1e-4, e.boundsPadding = 0, e.uvsFloat32 = null, e.indicesUint16 = null, e.batchable = !1, e.points = [], e.colors = [], e.uvs = [], e.indices = [], e.textureIds = [], e.graphicsData = [], e.drawCalls = [], e.batchDirty = -1, e.batches = [], e.dirty = 0, e.cacheDirty = -1, e.clearDirty = 0, e.shapeIndex = 0, e._bounds = new En(), e.boundsDirty = -1, e;
    }
    return Object.defineProperty(t.prototype, "bounds", {
      /**
       * Get the current bounds of the graphic geometry.
       * @readonly
       */
      get: function() {
        return this.updateBatches(), this.boundsDirty !== this.dirty && (this.boundsDirty = this.dirty, this.calculateBounds()), this._bounds;
      },
      enumerable: !1,
      configurable: !0
    }), t.prototype.invalidate = function() {
      this.boundsDirty = -1, this.dirty++, this.batchDirty++, this.shapeIndex = 0, this.points.length = 0, this.colors.length = 0, this.uvs.length = 0, this.indices.length = 0, this.textureIds.length = 0;
      for (var e = 0; e < this.drawCalls.length; e++)
        this.drawCalls[e].texArray.clear(), nn.push(this.drawCalls[e]);
      this.drawCalls.length = 0;
      for (var e = 0; e < this.batches.length; e++) {
        var r = this.batches[e];
        r.reset(), Fl.push(r);
      }
      this.batches.length = 0;
    }, t.prototype.clear = function() {
      return this.graphicsData.length > 0 && (this.invalidate(), this.clearDirty++, this.graphicsData.length = 0), this;
    }, t.prototype.drawShape = function(e, r, n, s) {
      r === void 0 && (r = null), n === void 0 && (n = null), s === void 0 && (s = null);
      var a = new Ll(e, r, n, s);
      return this.graphicsData.push(a), this.dirty++, this;
    }, t.prototype.drawHole = function(e, r) {
      if (r === void 0 && (r = null), !this.graphicsData.length)
        return null;
      var n = new Ll(e, null, null, r), s = this.graphicsData[this.graphicsData.length - 1];
      return n.lineStyle = s.lineStyle, s.holes.push(n), this.dirty++, this;
    }, t.prototype.destroy = function() {
      i.prototype.destroy.call(this);
      for (var e = 0; e < this.graphicsData.length; ++e)
        this.graphicsData[e].destroy();
      this.points.length = 0, this.points = null, this.colors.length = 0, this.colors = null, this.uvs.length = 0, this.uvs = null, this.indices.length = 0, this.indices = null, this.indexBuffer.destroy(), this.indexBuffer = null, this.graphicsData.length = 0, this.graphicsData = null, this.drawCalls.length = 0, this.drawCalls = null, this.batches.length = 0, this.batches = null, this._bounds = null;
    }, t.prototype.containsPoint = function(e) {
      for (var r = this.graphicsData, n = 0; n < r.length; ++n) {
        var s = r[n];
        if (s.fillStyle.visible && s.shape && (s.matrix ? s.matrix.applyInverse(e, Br) : Br.copyFrom(e), s.shape.contains(Br.x, Br.y))) {
          var a = !1;
          if (s.holes)
            for (var o = 0; o < s.holes.length; o++) {
              var h = s.holes[o];
              if (h.shape.contains(Br.x, Br.y)) {
                a = !0;
                break;
              }
            }
          if (!a)
            return !0;
        }
      }
      return !1;
    }, t.prototype.updateBatches = function() {
      if (!this.graphicsData.length) {
        this.batchable = !0;
        return;
      }
      if (this.validateBatching()) {
        this.cacheDirty = this.dirty;
        var e = this.uvs, r = this.graphicsData, n = null, s = null;
        this.batches.length > 0 && (n = this.batches[this.batches.length - 1], s = n.style);
        for (var a = this.shapeIndex; a < r.length; a++) {
          this.shapeIndex++;
          var o = r[a], h = o.fillStyle, l = o.lineStyle, u = ua[o.type];
          u.build(o), o.matrix && this.transformPoints(o.points, o.matrix), (h.visible || l.visible) && this.processHoles(o.holes);
          for (var c = 0; c < 2; c++) {
            var f = c === 0 ? h : l;
            if (f.visible) {
              var p = f.texture.baseTexture, v = this.indices.length, m = this.points.length / 2;
              p.wrapMode = Ie.REPEAT, c === 0 ? this.processFill(o) : this.processLine(o);
              var d = this.points.length / 2 - m;
              d !== 0 && (n && !this._compareStyles(s, f) && (n.end(v, m), n = null), n || (n = Fl.pop() || new ty(), n.begin(f, v, m), this.batches.push(n), s = f), this.addUvs(this.points, e, f.texture, m, d, f.matrix));
            }
          }
        }
        var x = this.indices.length, S = this.points.length / 2;
        if (n && n.end(x, S), this.batches.length === 0) {
          this.batchable = !0;
          return;
        }
        var C = S > 65535;
        this.indicesUint16 && this.indices.length === this.indicesUint16.length && C === this.indicesUint16.BYTES_PER_ELEMENT > 2 ? this.indicesUint16.set(this.indices) : this.indicesUint16 = C ? new Uint32Array(this.indices) : new Uint16Array(this.indices), this.batchable = this.isBatchable(), this.batchable ? this.packBatches() : this.buildDrawCalls();
      }
    }, t.prototype._compareStyles = function(e, r) {
      return !(!e || !r || e.texture.baseTexture !== r.texture.baseTexture || e.color + e.alpha !== r.color + r.alpha || !!e.native != !!r.native);
    }, t.prototype.validateBatching = function() {
      if (this.dirty === this.cacheDirty || !this.graphicsData.length)
        return !1;
      for (var e = 0, r = this.graphicsData.length; e < r; e++) {
        var n = this.graphicsData[e], s = n.fillStyle, a = n.lineStyle;
        if (s && !s.texture.baseTexture.valid || a && !a.texture.baseTexture.valid)
          return !1;
      }
      return !0;
    }, t.prototype.packBatches = function() {
      this.batchDirty++, this.uvsFloat32 = new Float32Array(this.uvs);
      for (var e = this.batches, r = 0, n = e.length; r < n; r++)
        for (var s = e[r], a = 0; a < s.size; a++) {
          var o = s.start + a;
          this.indicesUint16[o] = this.indicesUint16[o] - s.attribStart;
        }
    }, t.prototype.isBatchable = function() {
      if (this.points.length > 65535 * 2)
        return !1;
      for (var e = this.batches, r = 0; r < e.length; r++)
        if (e[r].style.native)
          return !1;
      return this.points.length < t.BATCHABLE_SIZE * 2;
    }, t.prototype.buildDrawCalls = function() {
      for (var e = ++pt._globalBatch, r = 0; r < this.drawCalls.length; r++)
        this.drawCalls[r].texArray.clear(), nn.push(this.drawCalls[r]);
      this.drawCalls.length = 0;
      var n = this.colors, s = this.textureIds, a = nn.pop();
      a || (a = new Aa(), a.texArray = new Ia()), a.texArray.count = 0, a.start = 0, a.size = 0, a.type = ve.TRIANGLES;
      var o = 0, h = null, l = 0, u = !1, c = ve.TRIANGLES, f = 0;
      this.drawCalls.push(a);
      for (var r = 0; r < this.batches.length; r++) {
        var p = this.batches[r], v = 8, m = p.style, d = m.texture.baseTexture;
        u !== !!m.native && (u = !!m.native, c = u ? ve.LINES : ve.TRIANGLES, h = null, o = v, e++), h !== d && (h = d, d._batchEnabled !== e && (o === v && (e++, o = 0, a.size > 0 && (a = nn.pop(), a || (a = new Aa(), a.texArray = new Ia()), this.drawCalls.push(a)), a.start = f, a.size = 0, a.texArray.count = 0, a.type = c), d.touched = 1, d._batchEnabled = e, d._batchLocation = o, d.wrapMode = Ie.REPEAT, a.texArray.elements[a.texArray.count++] = d, o++)), a.size += p.size, f += p.size, l = d._batchLocation, this.addColors(n, m.color, m.alpha, p.attribSize, p.attribStart), this.addTextureIds(s, l, p.attribSize, p.attribStart);
      }
      pt._globalBatch = e, this.packAttributes();
    }, t.prototype.packAttributes = function() {
      for (var e = this.points, r = this.uvs, n = this.colors, s = this.textureIds, a = new ArrayBuffer(e.length * 3 * 4), o = new Float32Array(a), h = new Uint32Array(a), l = 0, u = 0; u < e.length / 2; u++)
        o[l++] = e[u * 2], o[l++] = e[u * 2 + 1], o[l++] = r[u * 2], o[l++] = r[u * 2 + 1], h[l++] = n[u], o[l++] = s[u];
      this._buffer.update(a), this._indexBuffer.update(this.indicesUint16);
    }, t.prototype.processFill = function(e) {
      if (e.holes.length)
        tc.triangulate(e, this);
      else {
        var r = ua[e.type];
        r.triangulate(e, this);
      }
    }, t.prototype.processLine = function(e) {
      Ol(e, this);
      for (var r = 0; r < e.holes.length; r++)
        Ol(e.holes[r], this);
    }, t.prototype.processHoles = function(e) {
      for (var r = 0; r < e.length; r++) {
        var n = e[r], s = ua[n.type];
        s.build(n), n.matrix && this.transformPoints(n.points, n.matrix);
      }
    }, t.prototype.calculateBounds = function() {
      var e = this._bounds;
      e.clear(), e.addVertexData(this.points, 0, this.points.length), e.pad(this.boundsPadding, this.boundsPadding);
    }, t.prototype.transformPoints = function(e, r) {
      for (var n = 0; n < e.length / 2; n++) {
        var s = e[n * 2], a = e[n * 2 + 1];
        e[n * 2] = r.a * s + r.c * a + r.tx, e[n * 2 + 1] = r.b * s + r.d * a + r.ty;
      }
    }, t.prototype.addColors = function(e, r, n, s, a) {
      a === void 0 && (a = 0);
      var o = (r >> 16) + (r & 65280) + ((r & 255) << 16), h = uo(o, n);
      e.length = Math.max(e.length, a + s);
      for (var l = 0; l < s; l++)
        e[a + l] = h;
    }, t.prototype.addTextureIds = function(e, r, n, s) {
      s === void 0 && (s = 0), e.length = Math.max(e.length, s + n);
      for (var a = 0; a < n; a++)
        e[s + a] = r;
    }, t.prototype.addUvs = function(e, r, n, s, a, o) {
      o === void 0 && (o = null);
      for (var h = 0, l = r.length, u = n.frame; h < a; ) {
        var c = e[(s + h) * 2], f = e[(s + h) * 2 + 1];
        if (o) {
          var p = o.a * c + o.c * f + o.tx;
          f = o.b * c + o.d * f + o.ty, c = p;
        }
        h++, r.push(c / u.width, f / u.height);
      }
      var v = n.baseTexture;
      (u.width < v.width || u.height < v.height) && this.adjustUvs(r, n, l, a);
    }, t.prototype.adjustUvs = function(e, r, n, s) {
      for (var a = r.baseTexture, o = 1e-6, h = n + s * 2, l = r.frame, u = l.width / a.width, c = l.height / a.height, f = l.x / l.width, p = l.y / l.height, v = Math.floor(e[n] + o), m = Math.floor(e[n + 1] + o), d = n + 2; d < h; d += 2)
        v = Math.min(v, Math.floor(e[d] + o)), m = Math.min(m, Math.floor(e[d + 1] + o));
      f -= v, p -= m;
      for (var d = n; d < h; d += 2)
        e[d] = (e[d] + f) * u, e[d + 1] = (e[d + 1] + p) * c;
    }, t.BATCHABLE_SIZE = 100, t;
  })(Wu)
), ry = (
  /** @class */
  (function(i) {
    vo(t, i);
    function t() {
      var e = i !== null && i.apply(this, arguments) || this;
      return e.width = 0, e.alignment = 0.5, e.native = !1, e.cap = Ke.BUTT, e.join = Ve.MITER, e.miterLimit = 10, e;
    }
    return t.prototype.clone = function() {
      var e = new t();
      return e.color = this.color, e.alpha = this.alpha, e.texture = this.texture, e.matrix = this.matrix, e.visible = this.visible, e.width = this.width, e.alignment = this.alignment, e.native = this.native, e.cap = this.cap, e.join = this.join, e.miterLimit = this.miterLimit, e;
    }, t.prototype.reset = function() {
      i.prototype.reset.call(this), this.color = 0, this.alignment = 0.5, this.width = 0, this.native = !1;
    }, t;
  })(Qu)
), iy = new Float32Array(3), ca = {}, Mn = (
  /** @class */
  (function(i) {
    vo(t, i);
    function t(e) {
      e === void 0 && (e = null);
      var r = i.call(this) || this;
      return r.shader = null, r.pluginName = "batch", r.currentPath = null, r.batches = [], r.batchTint = -1, r.batchDirty = -1, r.vertexData = null, r._fillStyle = new Qu(), r._lineStyle = new ry(), r._matrix = null, r._holeMode = !1, r.state = Mr.for2d(), r._geometry = e || new ey(), r._geometry.refCount++, r._transformID = -1, r.tint = 16777215, r.blendMode = ht.NORMAL, r;
    }
    return Object.defineProperty(t.prototype, "geometry", {
      /**
       * Includes vertex positions, face indices, normals, colors, UVs, and
       * custom attributes within buffers, reducing the cost of passing all
       * this data to the GPU. Can be shared between multiple Mesh or Graphics objects.
       * @readonly
       */
      get: function() {
        return this._geometry;
      },
      enumerable: !1,
      configurable: !0
    }), t.prototype.clone = function() {
      return this.finishPoly(), new t(this._geometry);
    }, Object.defineProperty(t.prototype, "blendMode", {
      get: function() {
        return this.state.blendMode;
      },
      /**
       * The blend mode to be applied to the graphic shape. Apply a value of
       * `PIXI.BLEND_MODES.NORMAL` to reset the blend mode.  Note that, since each
       * primitive in the GraphicsGeometry list is rendered sequentially, modes
       * such as `PIXI.BLEND_MODES.ADD` and `PIXI.BLEND_MODES.MULTIPLY` will
       * be applied per-primitive.
       * @default PIXI.BLEND_MODES.NORMAL
       */
      set: function(e) {
        this.state.blendMode = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "tint", {
      /**
       * The tint applied to each graphic shape. This is a hex value. A value of
       * 0xFFFFFF will remove any tint effect.
       * @default 0xFFFFFF
       */
      get: function() {
        return this._tint;
      },
      set: function(e) {
        this._tint = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "fill", {
      /**
       * The current fill style.
       * @readonly
       */
      get: function() {
        return this._fillStyle;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "line", {
      /**
       * The current line style.
       * @readonly
       */
      get: function() {
        return this._lineStyle;
      },
      enumerable: !1,
      configurable: !0
    }), t.prototype.lineStyle = function(e, r, n, s, a) {
      return e === void 0 && (e = null), r === void 0 && (r = 0), n === void 0 && (n = 1), s === void 0 && (s = 0.5), a === void 0 && (a = !1), typeof e == "number" && (e = { width: e, color: r, alpha: n, alignment: s, native: a }), this.lineTextureStyle(e);
    }, t.prototype.lineTextureStyle = function(e) {
      e = Object.assign({
        width: 0,
        texture: lt.WHITE,
        color: e && e.texture ? 16777215 : 0,
        alpha: 1,
        matrix: null,
        alignment: 0.5,
        native: !1,
        cap: Ke.BUTT,
        join: Ve.MITER,
        miterLimit: 10
      }, e), this.currentPath && this.startPoly();
      var r = e.width > 0 && e.alpha > 0;
      return r ? (e.matrix && (e.matrix = e.matrix.clone(), e.matrix.invert()), Object.assign(this._lineStyle, { visible: r }, e)) : this._lineStyle.reset(), this;
    }, t.prototype.startPoly = function() {
      if (this.currentPath) {
        var e = this.currentPath.points, r = this.currentPath.points.length;
        r > 2 && (this.drawShape(this.currentPath), this.currentPath = new cn(), this.currentPath.closeStroke = !1, this.currentPath.points.push(e[r - 2], e[r - 1]));
      } else
        this.currentPath = new cn(), this.currentPath.closeStroke = !1;
    }, t.prototype.finishPoly = function() {
      this.currentPath && (this.currentPath.points.length > 2 ? (this.drawShape(this.currentPath), this.currentPath = null) : this.currentPath.points.length = 0);
    }, t.prototype.moveTo = function(e, r) {
      return this.startPoly(), this.currentPath.points[0] = e, this.currentPath.points[1] = r, this;
    }, t.prototype.lineTo = function(e, r) {
      this.currentPath || this.moveTo(0, 0);
      var n = this.currentPath.points, s = n[n.length - 2], a = n[n.length - 1];
      return (s !== e || a !== r) && n.push(e, r), this;
    }, t.prototype._initCurve = function(e, r) {
      e === void 0 && (e = 0), r === void 0 && (r = 0), this.currentPath ? this.currentPath.points.length === 0 && (this.currentPath.points = [e, r]) : this.moveTo(e, r);
    }, t.prototype.quadraticCurveTo = function(e, r, n, s) {
      this._initCurve();
      var a = this.currentPath.points;
      return a.length === 0 && this.moveTo(0, 0), Q_.curveTo(e, r, n, s, a), this;
    }, t.prototype.bezierCurveTo = function(e, r, n, s, a, o) {
      return this._initCurve(), J_.curveTo(e, r, n, s, a, o, this.currentPath.points), this;
    }, t.prototype.arcTo = function(e, r, n, s, a) {
      this._initCurve(e, r);
      var o = this.currentPath.points, h = Dl.curveTo(e, r, n, s, a, o);
      if (h) {
        var l = h.cx, u = h.cy, c = h.radius, f = h.startAngle, p = h.endAngle, v = h.anticlockwise;
        this.arc(l, u, c, f, p, v);
      }
      return this;
    }, t.prototype.arc = function(e, r, n, s, a, o) {
      if (o === void 0 && (o = !1), s === a)
        return this;
      !o && a <= s ? a += Tn : o && s <= a && (s += Tn);
      var h = a - s;
      if (h === 0)
        return this;
      var l = e + Math.cos(s) * n, u = r + Math.sin(s) * n, c = this._geometry.closePointEps, f = this.currentPath ? this.currentPath.points : null;
      if (f) {
        var p = Math.abs(f[f.length - 2] - l), v = Math.abs(f[f.length - 1] - u);
        p < c && v < c || f.push(l, u);
      } else
        this.moveTo(l, u), f = this.currentPath.points;
      return Dl.arc(l, u, e, r, n, s, a, o, f), this;
    }, t.prototype.beginFill = function(e, r) {
      return e === void 0 && (e = 0), r === void 0 && (r = 1), this.beginTextureFill({ texture: lt.WHITE, color: e, alpha: r });
    }, t.prototype.beginTextureFill = function(e) {
      e = Object.assign({
        texture: lt.WHITE,
        color: 16777215,
        alpha: 1,
        matrix: null
      }, e), this.currentPath && this.startPoly();
      var r = e.alpha > 0;
      return r ? (e.matrix && (e.matrix = e.matrix.clone(), e.matrix.invert()), Object.assign(this._fillStyle, { visible: r }, e)) : this._fillStyle.reset(), this;
    }, t.prototype.endFill = function() {
      return this.finishPoly(), this._fillStyle.reset(), this;
    }, t.prototype.drawRect = function(e, r, n, s) {
      return this.drawShape(new vt(e, r, n, s));
    }, t.prototype.drawRoundedRect = function(e, r, n, s, a) {
      return this.drawShape(new hm(e, r, n, s, a));
    }, t.prototype.drawCircle = function(e, r, n) {
      return this.drawShape(new am(e, r, n));
    }, t.prototype.drawEllipse = function(e, r, n, s) {
      return this.drawShape(new om(e, r, n, s));
    }, t.prototype.drawPolygon = function() {
      for (var e = arguments, r = [], n = 0; n < arguments.length; n++)
        r[n] = e[n];
      var s, a = !0, o = r[0];
      o.points ? (a = o.closeStroke, s = o.points) : Array.isArray(r[0]) ? s = r[0] : s = r;
      var h = new cn(s);
      return h.closeStroke = a, this.drawShape(h), this;
    }, t.prototype.drawShape = function(e) {
      return this._holeMode ? this._geometry.drawHole(e, this._matrix) : this._geometry.drawShape(e, this._fillStyle.clone(), this._lineStyle.clone(), this._matrix), this;
    }, t.prototype.clear = function() {
      return this._geometry.clear(), this._lineStyle.reset(), this._fillStyle.reset(), this._boundsID++, this._matrix = null, this._holeMode = !1, this.currentPath = null, this;
    }, t.prototype.isFastRect = function() {
      var e = this._geometry.graphicsData;
      return e.length === 1 && e[0].shape.type === kt.RECT && !e[0].matrix && !e[0].holes.length && !(e[0].lineStyle.visible && e[0].lineStyle.width);
    }, t.prototype._render = function(e) {
      this.finishPoly();
      var r = this._geometry;
      r.updateBatches(), r.batchable ? (this.batchDirty !== r.batchDirty && this._populateBatches(), this._renderBatched(e)) : (e.batch.flush(), this._renderDirect(e));
    }, t.prototype._populateBatches = function() {
      var e = this._geometry, r = this.blendMode, n = e.batches.length;
      this.batchTint = -1, this._transformID = -1, this.batchDirty = e.batchDirty, this.batches.length = n, this.vertexData = new Float32Array(e.points);
      for (var s = 0; s < n; s++) {
        var a = e.batches[s], o = a.style.color, h = new Float32Array(this.vertexData.buffer, a.attribStart * 4 * 2, a.attribSize * 2), l = new Float32Array(e.uvsFloat32.buffer, a.attribStart * 4 * 2, a.attribSize * 2), u = new Uint16Array(e.indicesUint16.buffer, a.start * 2, a.size), c = {
          vertexData: h,
          blendMode: r,
          indices: u,
          uvs: l,
          _batchRGB: Yr(o),
          _tintRGB: o,
          _texture: a.style.texture,
          alpha: a.style.alpha,
          worldAlpha: 1
        };
        this.batches[s] = c;
      }
    }, t.prototype._renderBatched = function(e) {
      if (this.batches.length) {
        e.batch.setObjectRenderer(e.plugins[this.pluginName]), this.calculateVertices(), this.calculateTints();
        for (var r = 0, n = this.batches.length; r < n; r++) {
          var s = this.batches[r];
          s.worldAlpha = this.worldAlpha * s.alpha, e.plugins[this.pluginName].render(s);
        }
      }
    }, t.prototype._renderDirect = function(e) {
      var r = this._resolveDirectShader(e), n = this._geometry, s = this.tint, a = this.worldAlpha, o = r.uniforms, h = n.drawCalls;
      o.translationMatrix = this.transform.worldTransform, o.tint[0] = (s >> 16 & 255) / 255 * a, o.tint[1] = (s >> 8 & 255) / 255 * a, o.tint[2] = (s & 255) / 255 * a, o.tint[3] = a, e.shader.bind(r), e.geometry.bind(n, r), e.state.set(this.state);
      for (var l = 0, u = h.length; l < u; l++)
        this._renderDrawCallDirect(e, n.drawCalls[l]);
    }, t.prototype._renderDrawCallDirect = function(e, r) {
      for (var n = r.texArray, s = r.type, a = r.size, o = r.start, h = n.count, l = 0; l < h; l++)
        e.texture.bind(n.elements[l], l);
      e.geometry.draw(s, a, o);
    }, t.prototype._resolveDirectShader = function(e) {
      var r = this.shader, n = this.pluginName;
      if (!r) {
        if (!ca[n]) {
          for (var s = e.plugins[n].MAX_TEXTURES, a = new Int32Array(s), o = 0; o < s; o++)
            a[o] = o;
          var h = {
            tint: new Float32Array([1, 1, 1, 1]),
            translationMatrix: new At(),
            default: Sr.from({ uSamplers: a }, !0)
          }, l = e.plugins[n]._shader.program;
          ca[n] = new Je(l, h);
        }
        r = ca[n];
      }
      return r;
    }, t.prototype._calculateBounds = function() {
      this.finishPoly();
      var e = this._geometry;
      if (e.graphicsData.length) {
        var r = e.bounds, n = r.minX, s = r.minY, a = r.maxX, o = r.maxY;
        this._bounds.addFrame(this.transform, n, s, a, o);
      }
    }, t.prototype.containsPoint = function(e) {
      return this.worldTransform.applyInverse(e, t._TEMP_POINT), this._geometry.containsPoint(t._TEMP_POINT);
    }, t.prototype.calculateTints = function() {
      if (this.batchTint !== this.tint) {
        this.batchTint = this.tint;
        for (var e = Yr(this.tint, iy), r = 0; r < this.batches.length; r++) {
          var n = this.batches[r], s = n._batchRGB, a = e[0] * s[0] * 255, o = e[1] * s[1] * 255, h = e[2] * s[2] * 255, l = (a << 16) + (o << 8) + (h | 0);
          n._tintRGB = (l >> 16) + (l & 65280) + ((l & 255) << 16);
        }
      }
    }, t.prototype.calculateVertices = function() {
      var e = this.transform._worldID;
      if (this._transformID !== e) {
        this._transformID = e;
        for (var r = this.transform.worldTransform, n = r.a, s = r.b, a = r.c, o = r.d, h = r.tx, l = r.ty, u = this._geometry.points, c = this.vertexData, f = 0, p = 0; p < u.length; p += 2) {
          var v = u[p], m = u[p + 1];
          c[f++] = n * v + a * m + h, c[f++] = o * m + s * v + l;
        }
      }
    }, t.prototype.closePath = function() {
      var e = this.currentPath;
      return e && (e.closeStroke = !0, this.finishPoly()), this;
    }, t.prototype.setMatrix = function(e) {
      return this._matrix = e, this;
    }, t.prototype.beginHole = function() {
      return this.finishPoly(), this._holeMode = !0, this;
    }, t.prototype.endHole = function() {
      return this.finishPoly(), this._holeMode = !1, this;
    }, t.prototype.destroy = function(e) {
      this._geometry.refCount--, this._geometry.refCount === 0 && this._geometry.dispose(), this._matrix = null, this.currentPath = null, this._lineStyle.destroy(), this._lineStyle = null, this._fillStyle.destroy(), this._fillStyle = null, this._geometry = null, this.shader = null, this.vertexData = null, this.batches.length = 0, this.batches = null, i.prototype.destroy.call(this, e);
    }, t.nextRoundedRectBehavior = !1, t._TEMP_POINT = new bt(), t;
  })(_e)
);
/*!
 * @pixi/sprite - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/sprite is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var ka = function(i, t) {
  return ka = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, ka(i, t);
};
function ny(i, t) {
  ka(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var ni = new bt(), sy = new Uint16Array([0, 1, 2, 0, 2, 3]), Mi = (
  /** @class */
  (function(i) {
    ny(t, i);
    function t(e) {
      var r = i.call(this) || this;
      return r._anchor = new Tr(r._onAnchorUpdate, r, e ? e.defaultAnchor.x : 0, e ? e.defaultAnchor.y : 0), r._texture = null, r._width = 0, r._height = 0, r._tint = null, r._tintRGB = null, r.tint = 16777215, r.blendMode = ht.NORMAL, r._cachedTint = 16777215, r.uvs = null, r.texture = e || lt.EMPTY, r.vertexData = new Float32Array(8), r.vertexTrimmedData = null, r._transformID = -1, r._textureID = -1, r._transformTrimmedID = -1, r._textureTrimmedID = -1, r.indices = sy, r.pluginName = "batch", r.isSprite = !0, r._roundPixels = it.ROUND_PIXELS, r;
    }
    return t.prototype._onTextureUpdate = function() {
      this._textureID = -1, this._textureTrimmedID = -1, this._cachedTint = 16777215, this._width && (this.scale.x = Xr(this.scale.x) * this._width / this._texture.orig.width), this._height && (this.scale.y = Xr(this.scale.y) * this._height / this._texture.orig.height);
    }, t.prototype._onAnchorUpdate = function() {
      this._transformID = -1, this._transformTrimmedID = -1;
    }, t.prototype.calculateVertices = function() {
      var e = this._texture;
      if (!(this._transformID === this.transform._worldID && this._textureID === e._updateID)) {
        this._textureID !== e._updateID && (this.uvs = this._texture._uvs.uvsFloat32), this._transformID = this.transform._worldID, this._textureID = e._updateID;
        var r = this.transform.worldTransform, n = r.a, s = r.b, a = r.c, o = r.d, h = r.tx, l = r.ty, u = this.vertexData, c = e.trim, f = e.orig, p = this._anchor, v = 0, m = 0, d = 0, x = 0;
        if (c ? (m = c.x - p._x * f.width, v = m + c.width, x = c.y - p._y * f.height, d = x + c.height) : (m = -p._x * f.width, v = m + f.width, x = -p._y * f.height, d = x + f.height), u[0] = n * m + a * x + h, u[1] = o * x + s * m + l, u[2] = n * v + a * x + h, u[3] = o * x + s * v + l, u[4] = n * v + a * d + h, u[5] = o * d + s * v + l, u[6] = n * m + a * d + h, u[7] = o * d + s * m + l, this._roundPixels)
          for (var S = it.RESOLUTION, C = 0; C < u.length; ++C)
            u[C] = Math.round((u[C] * S | 0) / S);
      }
    }, t.prototype.calculateTrimmedVertices = function() {
      if (!this.vertexTrimmedData)
        this.vertexTrimmedData = new Float32Array(8);
      else if (this._transformTrimmedID === this.transform._worldID && this._textureTrimmedID === this._texture._updateID)
        return;
      this._transformTrimmedID = this.transform._worldID, this._textureTrimmedID = this._texture._updateID;
      var e = this._texture, r = this.vertexTrimmedData, n = e.orig, s = this._anchor, a = this.transform.worldTransform, o = a.a, h = a.b, l = a.c, u = a.d, c = a.tx, f = a.ty, p = -s._x * n.width, v = p + n.width, m = -s._y * n.height, d = m + n.height;
      r[0] = o * p + l * m + c, r[1] = u * m + h * p + f, r[2] = o * v + l * m + c, r[3] = u * m + h * v + f, r[4] = o * v + l * d + c, r[5] = u * d + h * v + f, r[6] = o * p + l * d + c, r[7] = u * d + h * p + f;
    }, t.prototype._render = function(e) {
      this.calculateVertices(), e.batch.setObjectRenderer(e.plugins[this.pluginName]), e.plugins[this.pluginName].render(this);
    }, t.prototype._calculateBounds = function() {
      var e = this._texture.trim, r = this._texture.orig;
      !e || e.width === r.width && e.height === r.height ? (this.calculateVertices(), this._bounds.addQuad(this.vertexData)) : (this.calculateTrimmedVertices(), this._bounds.addQuad(this.vertexTrimmedData));
    }, t.prototype.getLocalBounds = function(e) {
      return this.children.length === 0 ? (this._localBounds || (this._localBounds = new En()), this._localBounds.minX = this._texture.orig.width * -this._anchor._x, this._localBounds.minY = this._texture.orig.height * -this._anchor._y, this._localBounds.maxX = this._texture.orig.width * (1 - this._anchor._x), this._localBounds.maxY = this._texture.orig.height * (1 - this._anchor._y), e || (this._localBoundsRect || (this._localBoundsRect = new vt()), e = this._localBoundsRect), this._localBounds.getRectangle(e)) : i.prototype.getLocalBounds.call(this, e);
    }, t.prototype.containsPoint = function(e) {
      this.worldTransform.applyInverse(e, ni);
      var r = this._texture.orig.width, n = this._texture.orig.height, s = -r * this.anchor.x, a = 0;
      return ni.x >= s && ni.x < s + r && (a = -n * this.anchor.y, ni.y >= a && ni.y < a + n);
    }, t.prototype.destroy = function(e) {
      i.prototype.destroy.call(this, e), this._texture.off("update", this._onTextureUpdate, this), this._anchor = null;
      var r = typeof e == "boolean" ? e : e && e.texture;
      if (r) {
        var n = typeof e == "boolean" ? e : e && e.baseTexture;
        this._texture.destroy(!!n);
      }
      this._texture = null;
    }, t.from = function(e, r) {
      var n = e instanceof lt ? e : lt.from(e, r);
      return new t(n);
    }, Object.defineProperty(t.prototype, "roundPixels", {
      get: function() {
        return this._roundPixels;
      },
      /**
       * If true PixiJS will Math.floor() x/y values when rendering, stopping pixel interpolation.
       *
       * Advantages can include sharper image quality (like text) and faster rendering on canvas.
       * The main disadvantage is movement of objects may appear less smooth.
       *
       * To set the global default, change {@link PIXI.settings.ROUND_PIXELS}.
       * @default false
       */
      set: function(e) {
        this._roundPixels !== e && (this._transformID = -1), this._roundPixels = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "width", {
      /** The width of the sprite, setting this will actually modify the scale to achieve the value set. */
      get: function() {
        return Math.abs(this.scale.x) * this._texture.orig.width;
      },
      set: function(e) {
        var r = Xr(this.scale.x) || 1;
        this.scale.x = r * e / this._texture.orig.width, this._width = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "height", {
      /** The height of the sprite, setting this will actually modify the scale to achieve the value set. */
      get: function() {
        return Math.abs(this.scale.y) * this._texture.orig.height;
      },
      set: function(e) {
        var r = Xr(this.scale.y) || 1;
        this.scale.y = r * e / this._texture.orig.height, this._height = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "anchor", {
      /**
       * The anchor sets the origin point of the sprite. The default value is taken from the {@link PIXI.Texture|Texture}
       * and passed to the constructor.
       *
       * The default is `(0,0)`, this means the sprite's origin is the top left.
       *
       * Setting the anchor to `(0.5,0.5)` means the sprite's origin is centered.
       *
       * Setting the anchor to `(1,1)` would mean the sprite's origin point will be the bottom right corner.
       *
       * If you pass only single parameter, it will set both x and y to the same value as shown in the example below.
       * @example
       * const sprite = new PIXI.Sprite(texture);
       * sprite.anchor.set(0.5); // This will set the origin to center. (0.5) is same as (0.5, 0.5).
       */
      get: function() {
        return this._anchor;
      },
      set: function(e) {
        this._anchor.copyFrom(e);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "tint", {
      /**
       * The tint applied to the sprite. This is a hex value.
       *
       * A value of 0xFFFFFF will remove any tint effect.
       * @default 0xFFFFFF
       */
      get: function() {
        return this._tint;
      },
      set: function(e) {
        this._tint = e, this._tintRGB = (e >> 16) + (e & 65280) + ((e & 255) << 16);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "texture", {
      /** The texture that the sprite is using. */
      get: function() {
        return this._texture;
      },
      set: function(e) {
        this._texture !== e && (this._texture && this._texture.off("update", this._onTextureUpdate, this), this._texture = e || lt.EMPTY, this._cachedTint = 16777215, this._textureID = -1, this._textureTrimmedID = -1, e && (e.baseTexture.valid ? this._onTextureUpdate() : e.once("update", this._onTextureUpdate, this)));
      },
      enumerable: !1,
      configurable: !0
    }), t;
  })(_e)
);
/*!
 * @pixi/text - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/text is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Ga = function(i, t) {
  return Ga = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Ga(i, t);
};
function ay(i, t) {
  Ga(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var yi;
(function(i) {
  i[i.LINEAR_VERTICAL = 0] = "LINEAR_VERTICAL", i[i.LINEAR_HORIZONTAL = 1] = "LINEAR_HORIZONTAL";
})(yi || (yi = {}));
var fa = {
  align: "left",
  breakWords: !1,
  dropShadow: !1,
  dropShadowAlpha: 1,
  dropShadowAngle: Math.PI / 6,
  dropShadowBlur: 0,
  dropShadowColor: "black",
  dropShadowDistance: 5,
  fill: "black",
  fillGradientType: yi.LINEAR_VERTICAL,
  fillGradientStops: [],
  fontFamily: "Arial",
  fontSize: 26,
  fontStyle: "normal",
  fontVariant: "normal",
  fontWeight: "normal",
  letterSpacing: 0,
  lineHeight: 0,
  lineJoin: "miter",
  miterLimit: 10,
  padding: 0,
  stroke: "black",
  strokeThickness: 0,
  textBaseline: "alphabetic",
  trim: !1,
  whiteSpace: "pre",
  wordWrap: !1,
  wordWrapWidth: 100,
  leading: 0
}, oy = [
  "serif",
  "sans-serif",
  "monospace",
  "cursive",
  "fantasy",
  "system-ui"
], Wr = (
  /** @class */
  (function() {
    function i(t) {
      this.styleID = 0, this.reset(), pa(this, t, t);
    }
    return i.prototype.clone = function() {
      var t = {};
      return pa(t, this, fa), new i(t);
    }, i.prototype.reset = function() {
      pa(this, fa, fa);
    }, Object.defineProperty(i.prototype, "align", {
      /**
       * Alignment for multiline text ('left', 'center' or 'right'), does not affect single line text
       *
       * @member {string}
       */
      get: function() {
        return this._align;
      },
      set: function(t) {
        this._align !== t && (this._align = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "breakWords", {
      /** Indicates if lines can be wrapped within words, it needs wordWrap to be set to true. */
      get: function() {
        return this._breakWords;
      },
      set: function(t) {
        this._breakWords !== t && (this._breakWords = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "dropShadow", {
      /** Set a drop shadow for the text. */
      get: function() {
        return this._dropShadow;
      },
      set: function(t) {
        this._dropShadow !== t && (this._dropShadow = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "dropShadowAlpha", {
      /** Set alpha for the drop shadow. */
      get: function() {
        return this._dropShadowAlpha;
      },
      set: function(t) {
        this._dropShadowAlpha !== t && (this._dropShadowAlpha = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "dropShadowAngle", {
      /** Set a angle of the drop shadow. */
      get: function() {
        return this._dropShadowAngle;
      },
      set: function(t) {
        this._dropShadowAngle !== t && (this._dropShadowAngle = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "dropShadowBlur", {
      /** Set a shadow blur radius. */
      get: function() {
        return this._dropShadowBlur;
      },
      set: function(t) {
        this._dropShadowBlur !== t && (this._dropShadowBlur = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "dropShadowColor", {
      /** A fill style to be used on the dropshadow e.g 'red', '#00FF00'. */
      get: function() {
        return this._dropShadowColor;
      },
      set: function(t) {
        var e = da(t);
        this._dropShadowColor !== e && (this._dropShadowColor = e, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "dropShadowDistance", {
      /** Set a distance of the drop shadow. */
      get: function() {
        return this._dropShadowDistance;
      },
      set: function(t) {
        this._dropShadowDistance !== t && (this._dropShadowDistance = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "fill", {
      /**
       * A canvas fillstyle that will be used on the text e.g 'red', '#00FF00'.
       *
       * Can be an array to create a gradient eg ['#000000','#FFFFFF']
       * {@link https://developer.mozilla.org/en-US/docs/Web/API/CanvasRenderingContext2D/fillStyle|MDN}
       *
       * @member {string|string[]|number|number[]|CanvasGradient|CanvasPattern}
       */
      get: function() {
        return this._fill;
      },
      set: function(t) {
        var e = da(t);
        this._fill !== e && (this._fill = e, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "fillGradientType", {
      /**
       * If fill is an array of colours to create a gradient, this can change the type/direction of the gradient.
       *
       * @see PIXI.TEXT_GRADIENT
       */
      get: function() {
        return this._fillGradientType;
      },
      set: function(t) {
        this._fillGradientType !== t && (this._fillGradientType = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "fillGradientStops", {
      /**
       * If fill is an array of colours to create a gradient, this array can set the stop points
       * (numbers between 0 and 1) for the color, overriding the default behaviour of evenly spacing them.
       */
      get: function() {
        return this._fillGradientStops;
      },
      set: function(t) {
        hy(this._fillGradientStops, t) || (this._fillGradientStops = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "fontFamily", {
      /** The font family. */
      get: function() {
        return this._fontFamily;
      },
      set: function(t) {
        this.fontFamily !== t && (this._fontFamily = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "fontSize", {
      /**
       * The font size
       * (as a number it converts to px, but as a string, equivalents are '26px','20pt','160%' or '1.6em')
       */
      get: function() {
        return this._fontSize;
      },
      set: function(t) {
        this._fontSize !== t && (this._fontSize = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "fontStyle", {
      /**
       * The font style
       * ('normal', 'italic' or 'oblique')
       *
       * @member {string}
       */
      get: function() {
        return this._fontStyle;
      },
      set: function(t) {
        this._fontStyle !== t && (this._fontStyle = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "fontVariant", {
      /**
       * The font variant
       * ('normal' or 'small-caps')
       *
       * @member {string}
       */
      get: function() {
        return this._fontVariant;
      },
      set: function(t) {
        this._fontVariant !== t && (this._fontVariant = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "fontWeight", {
      /**
       * The font weight
       * ('normal', 'bold', 'bolder', 'lighter' and '100', '200', '300', '400', '500', '600', '700', 800' or '900')
       *
       * @member {string}
       */
      get: function() {
        return this._fontWeight;
      },
      set: function(t) {
        this._fontWeight !== t && (this._fontWeight = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "letterSpacing", {
      /** The amount of spacing between letters, default is 0. */
      get: function() {
        return this._letterSpacing;
      },
      set: function(t) {
        this._letterSpacing !== t && (this._letterSpacing = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "lineHeight", {
      /** The line height, a number that represents the vertical space that a letter uses. */
      get: function() {
        return this._lineHeight;
      },
      set: function(t) {
        this._lineHeight !== t && (this._lineHeight = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "leading", {
      /** The space between lines. */
      get: function() {
        return this._leading;
      },
      set: function(t) {
        this._leading !== t && (this._leading = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "lineJoin", {
      /**
       * The lineJoin property sets the type of corner created, it can resolve spiked text issues.
       * Default is 'miter' (creates a sharp corner).
       *
       * @member {string}
       */
      get: function() {
        return this._lineJoin;
      },
      set: function(t) {
        this._lineJoin !== t && (this._lineJoin = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "miterLimit", {
      /**
       * The miter limit to use when using the 'miter' lineJoin mode.
       *
       * This can reduce or increase the spikiness of rendered text.
       */
      get: function() {
        return this._miterLimit;
      },
      set: function(t) {
        this._miterLimit !== t && (this._miterLimit = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "padding", {
      /**
       * Occasionally some fonts are cropped. Adding some padding will prevent this from happening
       * by adding padding to all sides of the text.
       */
      get: function() {
        return this._padding;
      },
      set: function(t) {
        this._padding !== t && (this._padding = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "stroke", {
      /**
       * A canvas fillstyle that will be used on the text stroke
       * e.g 'blue', '#FCFF00'
       */
      get: function() {
        return this._stroke;
      },
      set: function(t) {
        var e = da(t);
        this._stroke !== e && (this._stroke = e, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "strokeThickness", {
      /**
       * A number that represents the thickness of the stroke.
       *
       * @default 0
       */
      get: function() {
        return this._strokeThickness;
      },
      set: function(t) {
        this._strokeThickness !== t && (this._strokeThickness = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "textBaseline", {
      /**
       * The baseline of the text that is rendered.
       *
       * @member {string}
       */
      get: function() {
        return this._textBaseline;
      },
      set: function(t) {
        this._textBaseline !== t && (this._textBaseline = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "trim", {
      /** Trim transparent borders. */
      get: function() {
        return this._trim;
      },
      set: function(t) {
        this._trim !== t && (this._trim = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "whiteSpace", {
      /**
       * How newlines and spaces should be handled.
       * Default is 'pre' (preserve, preserve).
       *
       *  value       | New lines     |   Spaces
       *  ---         | ---           |   ---
       * 'normal'     | Collapse      |   Collapse
       * 'pre'        | Preserve      |   Preserve
       * 'pre-line'   | Preserve      |   Collapse
       *
       * @member {string}
       */
      get: function() {
        return this._whiteSpace;
      },
      set: function(t) {
        this._whiteSpace !== t && (this._whiteSpace = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "wordWrap", {
      /** Indicates if word wrap should be used. */
      get: function() {
        return this._wordWrap;
      },
      set: function(t) {
        this._wordWrap !== t && (this._wordWrap = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "wordWrapWidth", {
      /** The width at which text will wrap, it needs wordWrap to be set to true. */
      get: function() {
        return this._wordWrapWidth;
      },
      set: function(t) {
        this._wordWrapWidth !== t && (this._wordWrapWidth = t, this.styleID++);
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.toFontString = function() {
      var t = typeof this.fontSize == "number" ? this.fontSize + "px" : this.fontSize, e = this.fontFamily;
      Array.isArray(this.fontFamily) || (e = this.fontFamily.split(","));
      for (var r = e.length - 1; r >= 0; r--) {
        var n = e[r].trim();
        !/([\"\'])[^\'\"]+\1/.test(n) && oy.indexOf(n) < 0 && (n = '"' + n + '"'), e[r] = n;
      }
      return this.fontStyle + " " + this.fontVariant + " " + this.fontWeight + " " + t + " " + e.join(",");
    }, i;
  })()
);
function Bl(i) {
  return typeof i == "number" ? wu(i) : (typeof i == "string" && i.indexOf("0x") === 0 && (i = i.replace("0x", "#")), i);
}
function da(i) {
  if (Array.isArray(i)) {
    for (var t = 0; t < i.length; ++t)
      i[t] = Bl(i[t]);
    return i;
  } else
    return Bl(i);
}
function hy(i, t) {
  if (!Array.isArray(i) || !Array.isArray(t) || i.length !== t.length)
    return !1;
  for (var e = 0; e < i.length; ++e)
    if (i[e] !== t[e])
      return !1;
  return !0;
}
function pa(i, t, e) {
  for (var r in e)
    Array.isArray(t[r]) ? i[r] = t[r].slice() : i[r] = t[r];
}
var sn = {
  // TextMetrics requires getImageData readback for measuring fonts.
  willReadFrequently: !0
}, Oe = (
  /** @class */
  (function() {
    function i(t, e, r, n, s, a, o, h, l) {
      this.text = t, this.style = e, this.width = r, this.height = n, this.lines = s, this.lineWidths = a, this.lineHeight = o, this.maxLineWidth = h, this.fontProperties = l;
    }
    return i.measureText = function(t, e, r, n) {
      n === void 0 && (n = i._canvas), r = r ?? e.wordWrap;
      var s = e.toFontString(), a = i.measureFont(s);
      a.fontSize === 0 && (a.fontSize = e.fontSize, a.ascent = e.fontSize);
      var o = n.getContext("2d", sn);
      o.font = s;
      for (var h = r ? i.wordWrap(t, e, n) : t, l = h.split(/(?:\r\n|\r|\n)/), u = new Array(l.length), c = 0, f = 0; f < l.length; f++) {
        var p = o.measureText(l[f]).width + (l[f].length - 1) * e.letterSpacing;
        u[f] = p, c = Math.max(c, p);
      }
      var v = c + e.strokeThickness;
      e.dropShadow && (v += e.dropShadowDistance);
      var m = e.lineHeight || a.fontSize + e.strokeThickness, d = Math.max(m, a.fontSize + e.strokeThickness) + (l.length - 1) * (m + e.leading);
      return e.dropShadow && (d += e.dropShadowDistance), new i(t, e, v, d, l, u, m + e.leading, c, a);
    }, i.wordWrap = function(t, e, r) {
      r === void 0 && (r = i._canvas);
      for (var n = r.getContext("2d", sn), s = 0, a = "", o = "", h = /* @__PURE__ */ Object.create(null), l = e.letterSpacing, u = e.whiteSpace, c = i.collapseSpaces(u), f = i.collapseNewlines(u), p = !c, v = e.wordWrapWidth + l, m = i.tokenize(t), d = 0; d < m.length; d++) {
        var x = m[d];
        if (i.isNewline(x)) {
          if (!f) {
            o += i.addLine(a), p = !c, a = "", s = 0;
            continue;
          }
          x = " ";
        }
        if (c) {
          var S = i.isBreakingSpace(x), C = i.isBreakingSpace(a[a.length - 1]);
          if (S && C)
            continue;
        }
        var D = i.getFromCache(x, l, h, n);
        if (D > v)
          if (a !== "" && (o += i.addLine(a), a = "", s = 0), i.canBreakWords(x, e.breakWords))
            for (var y = i.wordWrapSplit(x), b = 0; b < y.length; b++) {
              for (var g = y[b], B = 1; y[b + B]; ) {
                var R = y[b + B], L = g[g.length - 1];
                if (!i.canBreakChars(L, R, x, b, e.breakWords))
                  g += R;
                else
                  break;
                B++;
              }
              b += g.length - 1;
              var U = i.getFromCache(g, l, h, n);
              U + s > v && (o += i.addLine(a), p = !1, a = "", s = 0), a += g, s += U;
            }
          else {
            a.length > 0 && (o += i.addLine(a), a = "", s = 0);
            var N = d === m.length - 1;
            o += i.addLine(x, !N), p = !1, a = "", s = 0;
          }
        else
          D + s > v && (p = !1, o += i.addLine(a), a = "", s = 0), (a.length > 0 || !i.isBreakingSpace(x) || p) && (a += x, s += D);
      }
      return o += i.addLine(a, !1), o;
    }, i.addLine = function(t, e) {
      return e === void 0 && (e = !0), t = i.trimRight(t), t = e ? t + `
` : t, t;
    }, i.getFromCache = function(t, e, r, n) {
      var s = r[t];
      if (typeof s != "number") {
        var a = t.length * e;
        s = n.measureText(t).width + a, r[t] = s;
      }
      return s;
    }, i.collapseSpaces = function(t) {
      return t === "normal" || t === "pre-line";
    }, i.collapseNewlines = function(t) {
      return t === "normal";
    }, i.trimRight = function(t) {
      if (typeof t != "string")
        return "";
      for (var e = t.length - 1; e >= 0; e--) {
        var r = t[e];
        if (!i.isBreakingSpace(r))
          break;
        t = t.slice(0, -1);
      }
      return t;
    }, i.isNewline = function(t) {
      return typeof t != "string" ? !1 : i._newlines.indexOf(t.charCodeAt(0)) >= 0;
    }, i.isBreakingSpace = function(t, e) {
      return typeof t != "string" ? !1 : i._breakingSpaces.indexOf(t.charCodeAt(0)) >= 0;
    }, i.tokenize = function(t) {
      var e = [], r = "";
      if (typeof t != "string")
        return e;
      for (var n = 0; n < t.length; n++) {
        var s = t[n], a = t[n + 1];
        if (i.isBreakingSpace(s, a) || i.isNewline(s)) {
          r !== "" && (e.push(r), r = ""), e.push(s);
          continue;
        }
        r += s;
      }
      return r !== "" && e.push(r), e;
    }, i.canBreakWords = function(t, e) {
      return e;
    }, i.canBreakChars = function(t, e, r, n, s) {
      return !0;
    }, i.wordWrapSplit = function(t) {
      return t.split("");
    }, i.measureFont = function(t) {
      if (i._fonts[t])
        return i._fonts[t];
      var e = {
        ascent: 0,
        descent: 0,
        fontSize: 0
      }, r = i._canvas, n = i._context;
      n.font = t;
      var s = i.METRICS_STRING + i.BASELINE_SYMBOL, a = Math.ceil(n.measureText(s).width), o = Math.ceil(n.measureText(i.BASELINE_SYMBOL).width), h = Math.ceil(i.HEIGHT_MULTIPLIER * o);
      o = o * i.BASELINE_MULTIPLIER | 0, r.width = a, r.height = h, n.fillStyle = "#f00", n.fillRect(0, 0, a, h), n.font = t, n.textBaseline = "alphabetic", n.fillStyle = "#000", n.fillText(s, 0, o);
      var l = n.getImageData(0, 0, a, h).data, u = l.length, c = a * 4, f = 0, p = 0, v = !1;
      for (f = 0; f < o; ++f) {
        for (var m = 0; m < c; m += 4)
          if (l[p + m] !== 255) {
            v = !0;
            break;
          }
        if (!v)
          p += c;
        else
          break;
      }
      for (e.ascent = o - f, p = u - c, v = !1, f = h; f > o; --f) {
        for (var m = 0; m < c; m += 4)
          if (l[p + m] !== 255) {
            v = !0;
            break;
          }
        if (!v)
          p -= c;
        else
          break;
      }
      return e.descent = f - o, e.fontSize = e.ascent + e.descent, i._fonts[t] = e, e;
    }, i.clearMetrics = function(t) {
      t === void 0 && (t = ""), t ? delete i._fonts[t] : i._fonts = {};
    }, Object.defineProperty(i, "_canvas", {
      /**
       * Cached canvas element for measuring text
       * TODO: this should be private, but isn't because of backward compat, will fix later.
       * @ignore
       */
      get: function() {
        if (!i.__canvas) {
          var t = void 0;
          try {
            var e = new OffscreenCanvas(0, 0), r = e.getContext("2d", sn);
            if (r && r.measureText)
              return i.__canvas = e, e;
            t = it.ADAPTER.createCanvas();
          } catch {
            t = it.ADAPTER.createCanvas();
          }
          t.width = t.height = 10, i.__canvas = t;
        }
        return i.__canvas;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i, "_context", {
      /**
       * TODO: this should be private, but isn't because of backward compat, will fix later.
       * @ignore
       */
      get: function() {
        return i.__context || (i.__context = i._canvas.getContext("2d", sn)), i.__context;
      },
      enumerable: !1,
      configurable: !0
    }), i;
  })()
);
Oe._fonts = {};
Oe.METRICS_STRING = "|ÉqÅ";
Oe.BASELINE_SYMBOL = "M";
Oe.BASELINE_MULTIPLIER = 1.4;
Oe.HEIGHT_MULTIPLIER = 2;
Oe._newlines = [
  10,
  13
];
Oe._breakingSpaces = [
  9,
  32,
  8192,
  8193,
  8194,
  8195,
  8196,
  8197,
  8198,
  8200,
  8201,
  8202,
  8287,
  12288
];
var ly = {
  texture: !0,
  children: !1,
  baseTexture: !0
}, ec = (
  /** @class */
  (function(i) {
    ay(t, i);
    function t(e, r, n) {
      var s = this, a = !1;
      n || (n = it.ADAPTER.createCanvas(), a = !0), n.width = 3, n.height = 3;
      var o = lt.from(n);
      return o.orig = new vt(), o.trim = new vt(), s = i.call(this, o) || this, s._ownCanvas = a, s.canvas = n, s.context = n.getContext("2d", {
        // required for trimming to work without warnings
        willReadFrequently: !0
      }), s._resolution = it.RESOLUTION, s._autoResolution = !0, s._text = null, s._style = null, s._styleListener = null, s._font = "", s.text = e, s.style = r, s.localStyleID = -1, s;
    }
    return t.prototype.updateText = function(e) {
      var r = this._style;
      if (this.localStyleID !== r.styleID && (this.dirty = !0, this.localStyleID = r.styleID), !(!this.dirty && e)) {
        this._font = this._style.toFontString();
        var n = this.context, s = Oe.measureText(this._text || " ", this._style, this._style.wordWrap, this.canvas), a = s.width, o = s.height, h = s.lines, l = s.lineHeight, u = s.lineWidths, c = s.maxLineWidth, f = s.fontProperties;
        this.canvas.width = Math.ceil(Math.ceil(Math.max(1, a) + r.padding * 2) * this._resolution), this.canvas.height = Math.ceil(Math.ceil(Math.max(1, o) + r.padding * 2) * this._resolution), n.scale(this._resolution, this._resolution), n.clearRect(0, 0, this.canvas.width, this.canvas.height), n.font = this._font, n.lineWidth = r.strokeThickness, n.textBaseline = r.textBaseline, n.lineJoin = r.lineJoin, n.miterLimit = r.miterLimit;
        for (var p, v, m = r.dropShadow ? 2 : 1, d = 0; d < m; ++d) {
          var x = r.dropShadow && d === 0, S = x ? Math.ceil(Math.max(1, o) + r.padding * 2) : 0, C = S * this._resolution;
          if (x) {
            n.fillStyle = "black", n.strokeStyle = "black";
            var D = r.dropShadowColor, y = Yr(typeof D == "number" ? D : Pu(D)), b = r.dropShadowBlur * this._resolution, g = r.dropShadowDistance * this._resolution;
            n.shadowColor = "rgba(" + y[0] * 255 + "," + y[1] * 255 + "," + y[2] * 255 + "," + r.dropShadowAlpha + ")", n.shadowBlur = b, n.shadowOffsetX = Math.cos(r.dropShadowAngle) * g, n.shadowOffsetY = Math.sin(r.dropShadowAngle) * g + C;
          } else
            n.fillStyle = this._generateFillStyle(r, h, s), n.strokeStyle = r.stroke, n.shadowColor = "black", n.shadowBlur = 0, n.shadowOffsetX = 0, n.shadowOffsetY = 0;
          var B = (l - f.fontSize) / 2;
          (!t.nextLineHeightBehavior || l - f.fontSize < 0) && (B = 0);
          for (var R = 0; R < h.length; R++)
            p = r.strokeThickness / 2, v = r.strokeThickness / 2 + R * l + f.ascent + B, r.align === "right" ? p += c - u[R] : r.align === "center" && (p += (c - u[R]) / 2), r.stroke && r.strokeThickness && this.drawLetterSpacing(h[R], p + r.padding, v + r.padding - S, !0), r.fill && this.drawLetterSpacing(h[R], p + r.padding, v + r.padding - S);
        }
        this.updateTexture();
      }
    }, t.prototype.drawLetterSpacing = function(e, r, n, s) {
      s === void 0 && (s = !1);
      var a = this._style, o = a.letterSpacing, h = t.experimentalLetterSpacing && ("letterSpacing" in CanvasRenderingContext2D.prototype || "textLetterSpacing" in CanvasRenderingContext2D.prototype);
      if (o === 0 || h) {
        h && (this.context.letterSpacing = o, this.context.textLetterSpacing = o), s ? this.context.strokeText(e, r, n) : this.context.fillText(e, r, n);
        return;
      }
      for (var l = r, u = Array.from ? Array.from(e) : e.split(""), c = this.context.measureText(e).width, f = 0, p = 0; p < u.length; ++p) {
        var v = u[p];
        s ? this.context.strokeText(v, l, n) : this.context.fillText(v, l, n);
        for (var m = "", d = p + 1; d < u.length; ++d)
          m += u[d];
        f = this.context.measureText(m).width, l += c - f + o, c = f;
      }
    }, t.prototype.updateTexture = function() {
      var e = this.canvas;
      if (this._style.trim) {
        var r = rm(e);
        r.data && (e.width = r.width, e.height = r.height, this.context.putImageData(r.data, 0, 0));
      }
      var n = this._texture, s = this._style, a = s.trim ? 0 : s.padding, o = n.baseTexture;
      n.trim.width = n._frame.width = e.width / this._resolution, n.trim.height = n._frame.height = e.height / this._resolution, n.trim.x = -a, n.trim.y = -a, n.orig.width = n._frame.width - a * 2, n.orig.height = n._frame.height - a * 2, this._onTextureUpdate(), o.setRealSize(e.width, e.height, this._resolution), n.updateUvs(), this.dirty = !1;
    }, t.prototype._render = function(e) {
      this._autoResolution && this._resolution !== e.resolution && (this._resolution = e.resolution, this.dirty = !0), this.updateText(!0), i.prototype._render.call(this, e);
    }, t.prototype.updateTransform = function() {
      this.updateText(!0), i.prototype.updateTransform.call(this);
    }, t.prototype.getBounds = function(e, r) {
      return this.updateText(!0), this._textureID === -1 && (e = !1), i.prototype.getBounds.call(this, e, r);
    }, t.prototype.getLocalBounds = function(e) {
      return this.updateText(!0), i.prototype.getLocalBounds.call(this, e);
    }, t.prototype._calculateBounds = function() {
      this.calculateVertices(), this._bounds.addQuad(this.vertexData);
    }, t.prototype._generateFillStyle = function(e, r, n) {
      var s = e.fill;
      if (Array.isArray(s)) {
        if (s.length === 1)
          return s[0];
      } else return s;
      var a, o = e.dropShadow ? e.dropShadowDistance : 0, h = e.padding || 0, l = this.canvas.width / this._resolution - o - h * 2, u = this.canvas.height / this._resolution - o - h * 2, c = s.slice(), f = e.fillGradientStops.slice();
      if (!f.length)
        for (var p = c.length + 1, v = 1; v < p; ++v)
          f.push(v / p);
      if (c.unshift(s[0]), f.unshift(0), c.push(s[s.length - 1]), f.push(1), e.fillGradientType === yi.LINEAR_VERTICAL) {
        a = this.context.createLinearGradient(l / 2, h, l / 2, u + h);
        for (var m = n.fontProperties.fontSize + e.strokeThickness, v = 0; v < r.length; v++) {
          var d = n.lineHeight * (v - 1) + m, x = n.lineHeight * v, S = x;
          v > 0 && d > x && (S = (x + d) / 2);
          var C = x + m, D = n.lineHeight * (v + 1), y = C;
          v + 1 < r.length && D < C && (y = (C + D) / 2);
          for (var b = (y - S) / u, g = 0; g < c.length; g++) {
            var B = 0;
            typeof f[g] == "number" ? B = f[g] : B = g / c.length;
            var R = Math.min(1, Math.max(0, S / u + B * b));
            R = Number(R.toFixed(5)), a.addColorStop(R, c[g]);
          }
        }
      } else {
        a = this.context.createLinearGradient(h, u / 2, l + h, u / 2);
        for (var L = c.length + 1, U = 1, v = 0; v < c.length; v++) {
          var N = void 0;
          typeof f[v] == "number" ? N = f[v] : N = U / L, a.addColorStop(N, c[v]), U++;
        }
      }
      return a;
    }, t.prototype.destroy = function(e) {
      typeof e == "boolean" && (e = { children: e }), e = Object.assign({}, ly, e), i.prototype.destroy.call(this, e), this._ownCanvas && (this.canvas.height = this.canvas.width = 0), this.context = null, this.canvas = null, this._style = null;
    }, Object.defineProperty(t.prototype, "width", {
      /** The width of the Text, setting this will actually modify the scale to achieve the value set. */
      get: function() {
        return this.updateText(!0), Math.abs(this.scale.x) * this._texture.orig.width;
      },
      set: function(e) {
        this.updateText(!0);
        var r = Xr(this.scale.x) || 1;
        this.scale.x = r * e / this._texture.orig.width, this._width = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "height", {
      /** The height of the Text, setting this will actually modify the scale to achieve the value set. */
      get: function() {
        return this.updateText(!0), Math.abs(this.scale.y) * this._texture.orig.height;
      },
      set: function(e) {
        this.updateText(!0);
        var r = Xr(this.scale.y) || 1;
        this.scale.y = r * e / this._texture.orig.height, this._height = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "style", {
      /**
       * Set the style of the text.
       *
       * Set up an event listener to listen for changes on the style object and mark the text as dirty.
       */
      get: function() {
        return this._style;
      },
      set: function(e) {
        e = e || {}, e instanceof Wr ? this._style = e : this._style = new Wr(e), this.localStyleID = -1, this.dirty = !0;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "text", {
      /** Set the copy for the text object. To split a line you can use '\n'. */
      get: function() {
        return this._text;
      },
      set: function(e) {
        e = String(e ?? ""), this._text !== e && (this._text = e, this.dirty = !0);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "resolution", {
      /**
       * The resolution / device pixel ratio of the canvas.
       *
       * This is set to automatically match the renderer resolution by default, but can be overridden by setting manually.
       * @default 1
       */
      get: function() {
        return this._resolution;
      },
      set: function(e) {
        this._autoResolution = !1, this._resolution !== e && (this._resolution = e, this.dirty = !0);
      },
      enumerable: !1,
      configurable: !0
    }), t.nextLineHeightBehavior = !1, t.experimentalLetterSpacing = !1, t;
  })(Mi)
);
/*!
 * @pixi/prepare - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/prepare is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
it.UPLOADS_PER_FRAME = 4;
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Xa = function(i, t) {
  return Xa = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Xa(i, t);
};
function uy(i, t) {
  Xa(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var cy = (
  /** @class */
  (function() {
    function i(t) {
      this.maxItemsPerFrame = t, this.itemsLeft = 0;
    }
    return i.prototype.beginFrame = function() {
      this.itemsLeft = this.maxItemsPerFrame;
    }, i.prototype.allowedToUpload = function() {
      return this.itemsLeft-- > 0;
    }, i;
  })()
);
function fy(i, t) {
  var e = !1;
  if (i && i._textures && i._textures.length) {
    for (var r = 0; r < i._textures.length; r++)
      if (i._textures[r] instanceof lt) {
        var n = i._textures[r].baseTexture;
        t.indexOf(n) === -1 && (t.push(n), e = !0);
      }
  }
  return e;
}
function dy(i, t) {
  if (i.baseTexture instanceof pt) {
    var e = i.baseTexture;
    return t.indexOf(e) === -1 && t.push(e), !0;
  }
  return !1;
}
function py(i, t) {
  if (i._texture && i._texture instanceof lt) {
    var e = i._texture.baseTexture;
    return t.indexOf(e) === -1 && t.push(e), !0;
  }
  return !1;
}
function vy(i, t) {
  return t instanceof ec ? (t.updateText(!0), !0) : !1;
}
function my(i, t) {
  if (t instanceof Wr) {
    var e = t.toFontString();
    return Oe.measureFont(e), !0;
  }
  return !1;
}
function gy(i, t) {
  if (i instanceof ec) {
    t.indexOf(i.style) === -1 && t.push(i.style), t.indexOf(i) === -1 && t.push(i);
    var e = i._texture.baseTexture;
    return t.indexOf(e) === -1 && t.push(e), !0;
  }
  return !1;
}
function _y(i, t) {
  return i instanceof Wr ? (t.indexOf(i) === -1 && t.push(i), !0) : !1;
}
var yy = (
  /** @class */
  (function() {
    function i(t) {
      var e = this;
      this.limiter = new cy(it.UPLOADS_PER_FRAME), this.renderer = t, this.uploadHookHelper = null, this.queue = [], this.addHooks = [], this.uploadHooks = [], this.completes = [], this.ticking = !1, this.delayedTick = function() {
        e.queue && e.prepareItems();
      }, this.registerFindHook(gy), this.registerFindHook(_y), this.registerFindHook(fy), this.registerFindHook(dy), this.registerFindHook(py), this.registerUploadHook(vy), this.registerUploadHook(my);
    }
    return i.prototype.upload = function(t, e) {
      var r = this;
      return typeof t == "function" && (e = t, t = null), e && me("6.5.0", "BasePrepare.upload callback is deprecated, use the return Promise instead."), new Promise(function(n) {
        t && r.add(t);
        var s = function() {
          e == null || e(), n();
        };
        r.queue.length ? (r.completes.push(s), r.ticking || (r.ticking = !0, Ut.system.addOnce(r.tick, r, ze.UTILITY))) : s();
      });
    }, i.prototype.tick = function() {
      setTimeout(this.delayedTick, 0);
    }, i.prototype.prepareItems = function() {
      for (this.limiter.beginFrame(); this.queue.length && this.limiter.allowedToUpload(); ) {
        var t = this.queue[0], e = !1;
        if (t && !t._destroyed) {
          for (var r = 0, n = this.uploadHooks.length; r < n; r++)
            if (this.uploadHooks[r](this.uploadHookHelper, t)) {
              this.queue.shift(), e = !0;
              break;
            }
        }
        e || this.queue.shift();
      }
      if (this.queue.length)
        Ut.system.addOnce(this.tick, this, ze.UTILITY);
      else {
        this.ticking = !1;
        var s = this.completes.slice(0);
        this.completes.length = 0;
        for (var r = 0, n = s.length; r < n; r++)
          s[r]();
      }
    }, i.prototype.registerFindHook = function(t) {
      return t && this.addHooks.push(t), this;
    }, i.prototype.registerUploadHook = function(t) {
      return t && this.uploadHooks.push(t), this;
    }, i.prototype.add = function(t) {
      for (var e = 0, r = this.addHooks.length; e < r && !this.addHooks[e](t, this.queue); e++)
        ;
      if (t instanceof _e)
        for (var e = t.children.length - 1; e >= 0; e--)
          this.add(t.children[e]);
      return this;
    }, i.prototype.destroy = function() {
      this.ticking && Ut.system.remove(this.tick, this), this.ticking = !1, this.addHooks = null, this.uploadHooks = null, this.renderer = null, this.completes = null, this.queue = null, this.limiter = null, this.uploadHookHelper = null;
    }, i;
  })()
);
function rc(i, t) {
  return t instanceof pt ? (t._glTextures[i.CONTEXT_UID] || i.texture.bind(t), !0) : !1;
}
function xy(i, t) {
  if (!(t instanceof Mn))
    return !1;
  var e = t.geometry;
  t.finishPoly(), e.updateBatches();
  for (var r = e.batches, n = 0; n < r.length; n++) {
    var s = r[n].style.texture;
    s && rc(i, s.baseTexture);
  }
  return e.batchable || i.geometry.bind(e, t._resolveDirectShader(i)), !0;
}
function by(i, t) {
  return i instanceof Mn ? (t.push(i), !0) : !1;
}
var Ty = (
  /** @class */
  (function(i) {
    uy(t, i);
    function t(e) {
      var r = i.call(this, e) || this;
      return r.uploadHookHelper = r.renderer, r.registerFindHook(by), r.registerUploadHook(rc), r.registerUploadHook(xy), r;
    }
    return t.extension = {
      name: "prepare",
      type: _t.RendererPlugin
    }, t;
  })(yy)
);
/*!
 * @pixi/spritesheet - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/spritesheet is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
var Ey = (
  /** @class */
  (function() {
    function i(t, e, r) {
      r === void 0 && (r = null), this.linkedSheets = [], this._texture = t instanceof lt ? t : null, this.baseTexture = t instanceof pt ? t : this._texture.baseTexture, this.textures = {}, this.animations = {}, this.data = e;
      var n = this.baseTexture.resource;
      this.resolution = this._updateResolution(r || (n ? n.url : null)), this._frames = this.data.frames, this._frameKeys = Object.keys(this._frames), this._batchIndex = 0, this._callback = null;
    }
    return i.prototype._updateResolution = function(t) {
      t === void 0 && (t = null);
      var e = this.data.meta.scale, r = bn(t, null);
      return r === null && (r = e !== void 0 ? parseFloat(e) : 1), r !== 1 && this.baseTexture.setResolution(r), r;
    }, i.prototype.parse = function(t) {
      var e = this;
      return t && me("6.5.0", "Spritesheet.parse callback is deprecated, use the return Promise instead."), new Promise(function(r) {
        e._callback = function(n) {
          t == null || t(n), r(n);
        }, e._batchIndex = 0, e._frameKeys.length <= i.BATCH_SIZE ? (e._processFrames(0), e._processAnimations(), e._parseComplete()) : e._nextBatch();
      });
    }, i.prototype._processFrames = function(t) {
      for (var e = t, r = i.BATCH_SIZE; e - t < r && e < this._frameKeys.length; ) {
        var n = this._frameKeys[e], s = this._frames[n], a = s.frame;
        if (a) {
          var o = null, h = null, l = s.trimmed !== !1 && s.sourceSize ? s.sourceSize : s.frame, u = new vt(0, 0, Math.floor(l.w) / this.resolution, Math.floor(l.h) / this.resolution);
          s.rotated ? o = new vt(Math.floor(a.x) / this.resolution, Math.floor(a.y) / this.resolution, Math.floor(a.h) / this.resolution, Math.floor(a.w) / this.resolution) : o = new vt(Math.floor(a.x) / this.resolution, Math.floor(a.y) / this.resolution, Math.floor(a.w) / this.resolution, Math.floor(a.h) / this.resolution), s.trimmed !== !1 && s.spriteSourceSize && (h = new vt(Math.floor(s.spriteSourceSize.x) / this.resolution, Math.floor(s.spriteSourceSize.y) / this.resolution, Math.floor(a.w) / this.resolution, Math.floor(a.h) / this.resolution)), this.textures[n] = new lt(this.baseTexture, o, u, h, s.rotated ? 2 : 0, s.anchor), lt.addToCache(this.textures[n], n);
        }
        e++;
      }
    }, i.prototype._processAnimations = function() {
      var t = this.data.animations || {};
      for (var e in t) {
        this.animations[e] = [];
        for (var r = 0; r < t[e].length; r++) {
          var n = t[e][r];
          this.animations[e].push(this.textures[n]);
        }
      }
    }, i.prototype._parseComplete = function() {
      var t = this._callback;
      this._callback = null, this._batchIndex = 0, t.call(this, this.textures);
    }, i.prototype._nextBatch = function() {
      var t = this;
      this._processFrames(this._batchIndex * i.BATCH_SIZE), this._batchIndex++, setTimeout(function() {
        t._batchIndex * i.BATCH_SIZE < t._frameKeys.length ? t._nextBatch() : (t._processAnimations(), t._parseComplete());
      }, 0);
    }, i.prototype.destroy = function(t) {
      var e;
      t === void 0 && (t = !1);
      for (var r in this.textures)
        this.textures[r].destroy();
      this._frames = null, this._frameKeys = null, this.data = null, this.textures = null, t && ((e = this._texture) === null || e === void 0 || e.destroy(), this.baseTexture.destroy()), this._texture = null, this.baseTexture = null, this.linkedSheets = [];
    }, i.BATCH_SIZE = 1e3, i;
  })()
), Sy = (
  /** @class */
  (function() {
    function i() {
    }
    return i.use = function(t, e) {
      var r, n, s = this, a = t.name + "_image";
      if (!t.data || t.type !== Ot.TYPE.JSON || !t.data.frames || s.resources[a]) {
        e();
        return;
      }
      var o = (n = (r = t.data) === null || r === void 0 ? void 0 : r.meta) === null || n === void 0 ? void 0 : n.related_multi_packs;
      if (Array.isArray(o))
        for (var h = function(v) {
          if (typeof v != "string")
            return "continue";
          var m = v.replace(".json", ""), d = He.resolve(t.url.replace(s.baseUrl, ""), v);
          if (s.resources[m] || Object.values(s.resources).some(function(S) {
            return He.format(He.parse(S.url)) === d;
          }))
            return "continue";
          var x = {
            crossOrigin: t.crossOrigin,
            loadType: Ot.LOAD_TYPE.XHR,
            xhrType: Ot.XHR_RESPONSE_TYPE.JSON,
            parentResource: t,
            metadata: t.metadata
          };
          s.add(m, d, x);
        }, l = 0, u = o; l < u.length; l++) {
          var c = u[l];
          h(c);
        }
      var f = {
        crossOrigin: t.crossOrigin,
        metadata: t.metadata.imageMetadata,
        parentResource: t
      }, p = i.getResourcePath(t, s.baseUrl);
      s.add(a, p, f, function(m) {
        if (m.error) {
          e(m.error);
          return;
        }
        var d = new Ey(m.texture, t.data, t.url);
        d.parse().then(function() {
          t.spritesheet = d, t.textures = d.textures, e();
        });
      });
    }, i.getResourcePath = function(t, e) {
      return t.isDataUrl ? t.data.meta.image : He.resolve(t.url.replace(e, ""), t.data.meta.image);
    }, i.extension = _t.Loader, i;
  })()
);
/*!
 * @pixi/sprite-tiling - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/sprite-tiling is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Va = function(i, t) {
  return Va = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Va(i, t);
};
function ic(i, t) {
  Va(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var si = new bt();
(function(i) {
  ic(t, i);
  function t(e, r, n) {
    r === void 0 && (r = 100), n === void 0 && (n = 100);
    var s = i.call(this, e) || this;
    return s.tileTransform = new co(), s._width = r, s._height = n, s.uvMatrix = s.texture.uvMatrix || new po(e), s.pluginName = "tilingSprite", s.uvRespectAnchor = !1, s;
  }
  return Object.defineProperty(t.prototype, "clampMargin", {
    /**
     * Changes frame clamping in corresponding textureTransform, shortcut
     * Change to -0.5 to add a pixel to the edge, recommended for transparent trimmed textures in atlas
     * @default 0.5
     * @member {number}
     */
    get: function() {
      return this.uvMatrix.clampMargin;
    },
    set: function(e) {
      this.uvMatrix.clampMargin = e, this.uvMatrix.update(!0);
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "tileScale", {
    /** The scaling of the image that is being tiled. */
    get: function() {
      return this.tileTransform.scale;
    },
    set: function(e) {
      this.tileTransform.scale.copyFrom(e);
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "tilePosition", {
    /** The offset of the image that is being tiled. */
    get: function() {
      return this.tileTransform.position;
    },
    set: function(e) {
      this.tileTransform.position.copyFrom(e);
    },
    enumerable: !1,
    configurable: !0
  }), t.prototype._onTextureUpdate = function() {
    this.uvMatrix && (this.uvMatrix.texture = this._texture), this._cachedTint = 16777215;
  }, t.prototype._render = function(e) {
    var r = this._texture;
    !r || !r.valid || (this.tileTransform.updateLocalTransform(), this.uvMatrix.update(), e.batch.setObjectRenderer(e.plugins[this.pluginName]), e.plugins[this.pluginName].render(this));
  }, t.prototype._calculateBounds = function() {
    var e = this._width * -this._anchor._x, r = this._height * -this._anchor._y, n = this._width * (1 - this._anchor._x), s = this._height * (1 - this._anchor._y);
    this._bounds.addFrame(this.transform, e, r, n, s);
  }, t.prototype.getLocalBounds = function(e) {
    return this.children.length === 0 ? (this._bounds.minX = this._width * -this._anchor._x, this._bounds.minY = this._height * -this._anchor._y, this._bounds.maxX = this._width * (1 - this._anchor._x), this._bounds.maxY = this._height * (1 - this._anchor._y), e || (this._localBoundsRect || (this._localBoundsRect = new vt()), e = this._localBoundsRect), this._bounds.getRectangle(e)) : i.prototype.getLocalBounds.call(this, e);
  }, t.prototype.containsPoint = function(e) {
    this.worldTransform.applyInverse(e, si);
    var r = this._width, n = this._height, s = -r * this.anchor._x;
    if (si.x >= s && si.x < s + r) {
      var a = -n * this.anchor._y;
      if (si.y >= a && si.y < a + n)
        return !0;
    }
    return !1;
  }, t.prototype.destroy = function(e) {
    i.prototype.destroy.call(this, e), this.tileTransform = null, this.uvMatrix = null;
  }, t.from = function(e, r) {
    var n = e instanceof lt ? e : lt.from(e, r);
    return new t(n, r.width, r.height);
  }, Object.defineProperty(t.prototype, "width", {
    /** The width of the sprite, setting this will actually modify the scale to achieve the value set. */
    get: function() {
      return this._width;
    },
    set: function(e) {
      this._width = e;
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "height", {
    /** The height of the TilingSprite, setting this will actually modify the scale to achieve the value set. */
    get: function() {
      return this._height;
    },
    set: function(e) {
      this._height = e;
    },
    enumerable: !1,
    configurable: !0
  }), t;
})(Mi);
var wy = `#version 100
#define SHADER_NAME Tiling-Sprite-Simple-100

precision lowp float;

varying vec2 vTextureCoord;

uniform sampler2D uSampler;
uniform vec4 uColor;

void main(void)
{
    vec4 texSample = texture2D(uSampler, vTextureCoord);
    gl_FragColor = texSample * uColor;
}
`, Nl = `#version 100
#define SHADER_NAME Tiling-Sprite-100

precision lowp float;

attribute vec2 aVertexPosition;
attribute vec2 aTextureCoord;

uniform mat3 projectionMatrix;
uniform mat3 translationMatrix;
uniform mat3 uTransform;

varying vec2 vTextureCoord;

void main(void)
{
    gl_Position = vec4((projectionMatrix * translationMatrix * vec3(aVertexPosition, 1.0)).xy, 0.0, 1.0);

    vTextureCoord = (uTransform * vec3(aTextureCoord, 1.0)).xy;
}
`, Py = `#version 100
#ifdef GL_EXT_shader_texture_lod
    #extension GL_EXT_shader_texture_lod : enable
#endif
#define SHADER_NAME Tiling-Sprite-100

precision lowp float;

varying vec2 vTextureCoord;

uniform sampler2D uSampler;
uniform vec4 uColor;
uniform mat3 uMapCoord;
uniform vec4 uClampFrame;
uniform vec2 uClampOffset;

void main(void)
{
    vec2 coord = vTextureCoord + ceil(uClampOffset - vTextureCoord);
    coord = (uMapCoord * vec3(coord, 1.0)).xy;
    vec2 unclamped = coord;
    coord = clamp(coord, uClampFrame.xy, uClampFrame.zw);

    #ifdef GL_EXT_shader_texture_lod
        vec4 texSample = unclamped == coord
            ? texture2D(uSampler, coord) 
            : texture2DLodEXT(uSampler, coord, 0);
    #else
        vec4 texSample = texture2D(uSampler, coord);
    #endif

    gl_FragColor = texSample * uColor;
}
`, My = `#version 300 es
#define SHADER_NAME Tiling-Sprite-300

precision lowp float;

in vec2 aVertexPosition;
in vec2 aTextureCoord;

uniform mat3 projectionMatrix;
uniform mat3 translationMatrix;
uniform mat3 uTransform;

out vec2 vTextureCoord;

void main(void)
{
    gl_Position = vec4((projectionMatrix * translationMatrix * vec3(aVertexPosition, 1.0)).xy, 0.0, 1.0);

    vTextureCoord = (uTransform * vec3(aTextureCoord, 1.0)).xy;
}
`, Cy = `#version 300 es
#define SHADER_NAME Tiling-Sprite-100

precision lowp float;

in vec2 vTextureCoord;

out vec4 fragmentColor;

uniform sampler2D uSampler;
uniform vec4 uColor;
uniform mat3 uMapCoord;
uniform vec4 uClampFrame;
uniform vec2 uClampOffset;

void main(void)
{
    vec2 coord = vTextureCoord + ceil(uClampOffset - vTextureCoord);
    coord = (uMapCoord * vec3(coord, 1.0)).xy;
    vec2 unclamped = coord;
    coord = clamp(coord, uClampFrame.xy, uClampFrame.zw);

    vec4 texSample = texture(uSampler, coord, unclamped == coord ? 0.0f : -32.0f);// lod-bias very negative to force lod 0

    fragmentColor = texSample * uColor;
}
`, an = new At(), Ay = (
  /** @class */
  (function(i) {
    ic(t, i);
    function t(e) {
      var r = i.call(this, e) || this;
      return e.runners.contextChange.add(r), r.quad = new Uu(), r.state = Mr.for2d(), r;
    }
    return t.prototype.contextChange = function() {
      var e = this.renderer, r = { globals: e.globalUniforms };
      this.simpleShader = Je.from(Nl, wy, r), this.shader = e.context.webGLVersion > 1 ? Je.from(My, Cy, r) : Je.from(Nl, Py, r);
    }, t.prototype.render = function(e) {
      var r = this.renderer, n = this.quad, s = n.vertices;
      s[0] = s[6] = e._width * -e.anchor.x, s[1] = s[3] = e._height * -e.anchor.y, s[2] = s[4] = e._width * (1 - e.anchor.x), s[5] = s[7] = e._height * (1 - e.anchor.y);
      var a = e.uvRespectAnchor ? e.anchor.x : 0, o = e.uvRespectAnchor ? e.anchor.y : 0;
      s = n.uvs, s[0] = s[6] = -a, s[1] = s[3] = -o, s[2] = s[4] = 1 - a, s[5] = s[7] = 1 - o, n.invalidate();
      var h = e._texture, l = h.baseTexture, u = l.alphaMode > 0, c = e.tileTransform.localTransform, f = e.uvMatrix, p = l.isPowerOfTwo && h.frame.width === l.width && h.frame.height === l.height;
      p && (l._glTextures[r.CONTEXT_UID] ? p = l.wrapMode !== Ie.CLAMP : l.wrapMode === Ie.CLAMP && (l.wrapMode = Ie.REPEAT));
      var v = p ? this.simpleShader : this.shader, m = h.width, d = h.height, x = e._width, S = e._height;
      an.set(c.a * m / x, c.b * m / S, c.c * d / x, c.d * d / S, c.tx / x, c.ty / S), an.invert(), p ? an.prepend(f.mapCoord) : (v.uniforms.uMapCoord = f.mapCoord.toArray(!0), v.uniforms.uClampFrame = f.uClampFrame, v.uniforms.uClampOffset = f.uClampOffset), v.uniforms.uTransform = an.toArray(!0), v.uniforms.uColor = Au(e.tint, e.worldAlpha, v.uniforms.uColor, u), v.uniforms.translationMatrix = e.transform.worldTransform.toArray(!0), v.uniforms.uSampler = h, r.shader.bind(v), r.geometry.bind(n), this.state.blendMode = Cu(e.blendMode, u), r.state.set(this.state), r.geometry.draw(this.renderer.gl.TRIANGLES, 6, 0);
    }, t.extension = {
      name: "tilingSprite",
      type: _t.RendererPlugin
    }, t;
  })(On)
);
/*!
 * @pixi/mesh - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/mesh is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Ha = function(i, t) {
  return Ha = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Ha(i, t);
};
function mo(i, t) {
  Ha(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var Iy = (
  /** @class */
  (function() {
    function i(t, e) {
      this.uvBuffer = t, this.uvMatrix = e, this.data = null, this._bufferUpdateId = -1, this._textureUpdateId = -1, this._updateID = 0;
    }
    return i.prototype.update = function(t) {
      if (!(!t && this._bufferUpdateId === this.uvBuffer._updateID && this._textureUpdateId === this.uvMatrix._updateID)) {
        this._bufferUpdateId = this.uvBuffer._updateID, this._textureUpdateId = this.uvMatrix._updateID;
        var e = this.uvBuffer.data;
        (!this.data || this.data.length !== e.length) && (this.data = new Float32Array(e.length)), this.uvMatrix.multiplyUvs(e, this.data), this._updateID++;
      }
    }, i;
  })()
), va = new bt(), Ul = new cn(), xi = (
  /** @class */
  (function(i) {
    mo(t, i);
    function t(e, r, n, s) {
      s === void 0 && (s = ve.TRIANGLES);
      var a = i.call(this) || this;
      return a.geometry = e, a.shader = r, a.state = n || Mr.for2d(), a.drawMode = s, a.start = 0, a.size = 0, a.uvs = null, a.indices = null, a.vertexData = new Float32Array(1), a.vertexDirty = -1, a._transformID = -1, a._roundPixels = it.ROUND_PIXELS, a.batchUvs = null, a;
    }
    return Object.defineProperty(t.prototype, "geometry", {
      /**
       * Includes vertex positions, face indices, normals, colors, UVs, and
       * custom attributes within buffers, reducing the cost of passing all
       * this data to the GPU. Can be shared between multiple Mesh objects.
       */
      get: function() {
        return this._geometry;
      },
      set: function(e) {
        this._geometry !== e && (this._geometry && (this._geometry.refCount--, this._geometry.refCount === 0 && this._geometry.dispose()), this._geometry = e, this._geometry && this._geometry.refCount++, this.vertexDirty = -1);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "uvBuffer", {
      /**
       * To change mesh uv's, change its uvBuffer data and increment its _updateID.
       * @readonly
       */
      get: function() {
        return this.geometry.buffers[1];
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "verticesBuffer", {
      /**
       * To change mesh vertices, change its uvBuffer data and increment its _updateID.
       * Incrementing _updateID is optional because most of Mesh objects do it anyway.
       * @readonly
       */
      get: function() {
        return this.geometry.buffers[0];
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "material", {
      get: function() {
        return this.shader;
      },
      /** Alias for {@link PIXI.Mesh#shader}. */
      set: function(e) {
        this.shader = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "blendMode", {
      get: function() {
        return this.state.blendMode;
      },
      /**
       * The blend mode to be applied to the Mesh. Apply a value of
       * `PIXI.BLEND_MODES.NORMAL` to reset the blend mode.
       * @default PIXI.BLEND_MODES.NORMAL;
       */
      set: function(e) {
        this.state.blendMode = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "roundPixels", {
      get: function() {
        return this._roundPixels;
      },
      /**
       * If true PixiJS will Math.floor() x/y values when rendering, stopping pixel interpolation.
       * Advantages can include sharper image quality (like text) and faster rendering on canvas.
       * The main disadvantage is movement of objects may appear less smooth.
       * To set the global default, change {@link PIXI.settings.ROUND_PIXELS}
       * @default false
       */
      set: function(e) {
        this._roundPixels !== e && (this._transformID = -1), this._roundPixels = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "tint", {
      /**
       * The multiply tint applied to the Mesh. This is a hex value. A value of
       * `0xFFFFFF` will remove any tint effect.
       *
       * Null for non-MeshMaterial shaders
       * @default 0xFFFFFF
       */
      get: function() {
        return "tint" in this.shader ? this.shader.tint : null;
      },
      set: function(e) {
        this.shader.tint = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "texture", {
      /** The texture that the Mesh uses. Null for non-MeshMaterial shaders */
      get: function() {
        return "texture" in this.shader ? this.shader.texture : null;
      },
      set: function(e) {
        this.shader.texture = e;
      },
      enumerable: !1,
      configurable: !0
    }), t.prototype._render = function(e) {
      var r = this.geometry.buffers[0].data, n = this.shader;
      n.batchable && this.drawMode === ve.TRIANGLES && r.length < t.BATCHABLE_SIZE * 2 ? this._renderToBatch(e) : this._renderDefault(e);
    }, t.prototype._renderDefault = function(e) {
      var r = this.shader;
      r.alpha = this.worldAlpha, r.update && r.update(), e.batch.flush(), r.uniforms.translationMatrix = this.transform.worldTransform.toArray(!0), e.shader.bind(r), e.state.set(this.state), e.geometry.bind(this.geometry, r), e.geometry.draw(this.drawMode, this.size, this.start, this.geometry.instanceCount);
    }, t.prototype._renderToBatch = function(e) {
      var r = this.geometry, n = this.shader;
      n.uvMatrix && (n.uvMatrix.update(), this.calculateUvs()), this.calculateVertices(), this.indices = r.indexBuffer.data, this._tintRGB = n._tintRGB, this._texture = n.texture;
      var s = this.material.pluginName;
      e.batch.setObjectRenderer(e.plugins[s]), e.plugins[s].render(this);
    }, t.prototype.calculateVertices = function() {
      var e = this.geometry, r = e.buffers[0], n = r.data, s = r._updateID;
      if (!(s === this.vertexDirty && this._transformID === this.transform._worldID)) {
        this._transformID = this.transform._worldID, this.vertexData.length !== n.length && (this.vertexData = new Float32Array(n.length));
        for (var a = this.transform.worldTransform, o = a.a, h = a.b, l = a.c, u = a.d, c = a.tx, f = a.ty, p = this.vertexData, v = 0; v < p.length / 2; v++) {
          var m = n[v * 2], d = n[v * 2 + 1];
          p[v * 2] = o * m + l * d + c, p[v * 2 + 1] = h * m + u * d + f;
        }
        if (this._roundPixels)
          for (var x = it.RESOLUTION, v = 0; v < p.length; ++v)
            p[v] = Math.round((p[v] * x | 0) / x);
        this.vertexDirty = s;
      }
    }, t.prototype.calculateUvs = function() {
      var e = this.geometry.buffers[1], r = this.shader;
      r.uvMatrix.isSimple ? this.uvs = e.data : (this.batchUvs || (this.batchUvs = new Iy(e, r.uvMatrix)), this.batchUvs.update(), this.uvs = this.batchUvs.data);
    }, t.prototype._calculateBounds = function() {
      this.calculateVertices(), this._bounds.addVertexData(this.vertexData, 0, this.vertexData.length);
    }, t.prototype.containsPoint = function(e) {
      if (!this.getBounds().contains(e.x, e.y))
        return !1;
      this.worldTransform.applyInverse(e, va);
      for (var r = this.geometry.getBuffer("aVertexPosition").data, n = Ul.points, s = this.geometry.getIndex().data, a = s.length, o = this.drawMode === 4 ? 3 : 1, h = 0; h + 2 < a; h += o) {
        var l = s[h] * 2, u = s[h + 1] * 2, c = s[h + 2] * 2;
        if (n[0] = r[l], n[1] = r[l + 1], n[2] = r[u], n[3] = r[u + 1], n[4] = r[c], n[5] = r[c + 1], Ul.contains(va.x, va.y))
          return !0;
      }
      return !1;
    }, t.prototype.destroy = function(e) {
      i.prototype.destroy.call(this, e), this._cachedTexture && (this._cachedTexture.destroy(), this._cachedTexture = null), this.geometry = null, this.shader = null, this.state = null, this.uvs = null, this.indices = null, this.vertexData = null;
    }, t.BATCHABLE_SIZE = 100, t;
  })(_e)
), Ry = `varying vec2 vTextureCoord;
uniform vec4 uColor;

uniform sampler2D uSampler;

void main(void)
{
    gl_FragColor = texture2D(uSampler, vTextureCoord) * uColor;
}
`, Oy = `attribute vec2 aVertexPosition;
attribute vec2 aTextureCoord;

uniform mat3 projectionMatrix;
uniform mat3 translationMatrix;
uniform mat3 uTextureMatrix;

varying vec2 vTextureCoord;

void main(void)
{
    gl_Position = vec4((projectionMatrix * translationMatrix * vec3(aVertexPosition, 1.0)).xy, 0.0, 1.0);

    vTextureCoord = (uTextureMatrix * vec3(aTextureCoord, 1.0)).xy;
}
`, bi = (
  /** @class */
  (function(i) {
    mo(t, i);
    function t(e, r) {
      var n = this, s = {
        uSampler: e,
        alpha: 1,
        uTextureMatrix: At.IDENTITY,
        uColor: new Float32Array([1, 1, 1, 1])
      };
      return r = Object.assign({
        tint: 16777215,
        alpha: 1,
        pluginName: "batch"
      }, r), r.uniforms && Object.assign(s, r.uniforms), n = i.call(this, r.program || Pi.from(Oy, Ry), s) || this, n._colorDirty = !1, n.uvMatrix = new po(e), n.batchable = r.program === void 0, n.pluginName = r.pluginName, n.tint = r.tint, n.alpha = r.alpha, n;
    }
    return Object.defineProperty(t.prototype, "texture", {
      /** Reference to the texture being rendered. */
      get: function() {
        return this.uniforms.uSampler;
      },
      set: function(e) {
        this.uniforms.uSampler !== e && (!this.uniforms.uSampler.baseTexture.alphaMode != !e.baseTexture.alphaMode && (this._colorDirty = !0), this.uniforms.uSampler = e, this.uvMatrix.texture = e);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "alpha", {
      get: function() {
        return this._alpha;
      },
      /**
       * This gets automatically set by the object using this.
       * @default 1
       */
      set: function(e) {
        e !== this._alpha && (this._alpha = e, this._colorDirty = !0);
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "tint", {
      get: function() {
        return this._tint;
      },
      /**
       * Multiply tint for the material.
       * @default 0xFFFFFF
       */
      set: function(e) {
        e !== this._tint && (this._tint = e, this._tintRGB = (e >> 16) + (e & 65280) + ((e & 255) << 16), this._colorDirty = !0);
      },
      enumerable: !1,
      configurable: !0
    }), t.prototype.update = function() {
      if (this._colorDirty) {
        this._colorDirty = !1;
        var e = this.texture.baseTexture;
        Au(this._tint, this._alpha, this.uniforms.uColor, e.alphaMode);
      }
      this.uvMatrix.update() && (this.uniforms.uTextureMatrix = this.uvMatrix.mapCoord);
    }, t;
  })(Je)
), Dn = (
  /** @class */
  (function(i) {
    mo(t, i);
    function t(e, r, n) {
      var s = i.call(this) || this, a = new Bt(e), o = new Bt(r, !0), h = new Bt(n, !0, !0);
      return s.addAttribute("aVertexPosition", a, 2, !1, ot.FLOAT).addAttribute("aTextureCoord", o, 2, !1, ot.FLOAT).addIndex(h), s._updateId = -1, s;
    }
    return Object.defineProperty(t.prototype, "vertexDirtyId", {
      /**
       * If the vertex position is updated.
       * @readonly
       * @private
       */
      get: function() {
        return this.buffers[0]._updateID;
      },
      enumerable: !1,
      configurable: !0
    }), t;
  })(wi)
);
/*!
 * @pixi/text-bitmap - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/text-bitmap is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var ja = function(i, t) {
  return ja = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, ja(i, t);
};
function Dy(i, t) {
  ja(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var Cn = (
  /** @class */
  /* @__PURE__ */ (function() {
    function i() {
      this.info = [], this.common = [], this.page = [], this.char = [], this.kerning = [], this.distanceField = [];
    }
    return i;
  })()
), Fy = (
  /** @class */
  (function() {
    function i() {
    }
    return i.test = function(t) {
      return typeof t == "string" && t.indexOf("info face=") === 0;
    }, i.parse = function(t) {
      var e = t.match(/^[a-z]+\s+.+$/gm), r = {
        info: [],
        common: [],
        page: [],
        char: [],
        chars: [],
        kerning: [],
        kernings: [],
        distanceField: []
      };
      for (var n in e) {
        var s = e[n].match(/^[a-z]+/gm)[0], a = e[n].match(/[a-zA-Z]+=([^\s"']+|"([^"]*)")/gm), o = {};
        for (var h in a) {
          var l = a[h].split("="), u = l[0], c = l[1].replace(/"/gm, ""), f = parseFloat(c), p = isNaN(f) ? c : f;
          o[u] = p;
        }
        r[s].push(o);
      }
      var v = new Cn();
      return r.info.forEach(function(m) {
        return v.info.push({
          face: m.face,
          size: parseInt(m.size, 10)
        });
      }), r.common.forEach(function(m) {
        return v.common.push({
          lineHeight: parseInt(m.lineHeight, 10)
        });
      }), r.page.forEach(function(m) {
        return v.page.push({
          id: parseInt(m.id, 10),
          file: m.file
        });
      }), r.char.forEach(function(m) {
        return v.char.push({
          id: parseInt(m.id, 10),
          page: parseInt(m.page, 10),
          x: parseInt(m.x, 10),
          y: parseInt(m.y, 10),
          width: parseInt(m.width, 10),
          height: parseInt(m.height, 10),
          xoffset: parseInt(m.xoffset, 10),
          yoffset: parseInt(m.yoffset, 10),
          xadvance: parseInt(m.xadvance, 10)
        });
      }), r.kerning.forEach(function(m) {
        return v.kerning.push({
          first: parseInt(m.first, 10),
          second: parseInt(m.second, 10),
          amount: parseInt(m.amount, 10)
        });
      }), r.distanceField.forEach(function(m) {
        return v.distanceField.push({
          distanceRange: parseInt(m.distanceRange, 10),
          fieldType: m.fieldType
        });
      }), v;
    }, i;
  })()
), za = (
  /** @class */
  (function() {
    function i() {
    }
    return i.test = function(t) {
      return t instanceof XMLDocument && t.getElementsByTagName("page").length && t.getElementsByTagName("info")[0].getAttribute("face") !== null;
    }, i.parse = function(t) {
      for (var e = new Cn(), r = t.getElementsByTagName("info"), n = t.getElementsByTagName("common"), s = t.getElementsByTagName("page"), a = t.getElementsByTagName("char"), o = t.getElementsByTagName("kerning"), h = t.getElementsByTagName("distanceField"), l = 0; l < r.length; l++)
        e.info.push({
          face: r[l].getAttribute("face"),
          size: parseInt(r[l].getAttribute("size"), 10)
        });
      for (var l = 0; l < n.length; l++)
        e.common.push({
          lineHeight: parseInt(n[l].getAttribute("lineHeight"), 10)
        });
      for (var l = 0; l < s.length; l++)
        e.page.push({
          id: parseInt(s[l].getAttribute("id"), 10) || 0,
          file: s[l].getAttribute("file")
        });
      for (var l = 0; l < a.length; l++) {
        var u = a[l];
        e.char.push({
          id: parseInt(u.getAttribute("id"), 10),
          page: parseInt(u.getAttribute("page"), 10) || 0,
          x: parseInt(u.getAttribute("x"), 10),
          y: parseInt(u.getAttribute("y"), 10),
          width: parseInt(u.getAttribute("width"), 10),
          height: parseInt(u.getAttribute("height"), 10),
          xoffset: parseInt(u.getAttribute("xoffset"), 10),
          yoffset: parseInt(u.getAttribute("yoffset"), 10),
          xadvance: parseInt(u.getAttribute("xadvance"), 10)
        });
      }
      for (var l = 0; l < o.length; l++)
        e.kerning.push({
          first: parseInt(o[l].getAttribute("first"), 10),
          second: parseInt(o[l].getAttribute("second"), 10),
          amount: parseInt(o[l].getAttribute("amount"), 10)
        });
      for (var l = 0; l < h.length; l++)
        e.distanceField.push({
          fieldType: h[l].getAttribute("fieldType"),
          distanceRange: parseInt(h[l].getAttribute("distanceRange"), 10)
        });
      return e;
    }, i;
  })()
), Ly = (
  /** @class */
  (function() {
    function i() {
    }
    return i.test = function(t) {
      if (typeof t == "string" && t.indexOf("<font>") > -1) {
        var e = new globalThis.DOMParser().parseFromString(t, "text/xml");
        return za.test(e);
      }
      return !1;
    }, i.parse = function(t) {
      var e = new globalThis.DOMParser().parseFromString(t, "text/xml");
      return za.parse(e);
    }, i;
  })()
), ma = [
  Fy,
  za,
  Ly
];
function nc(i) {
  for (var t = 0; t < ma.length; t++)
    if (ma[t].test(i))
      return ma[t];
  return null;
}
function By(i, t, e, r, n, s) {
  var a = e.fill;
  if (Array.isArray(a)) {
    if (a.length === 1)
      return a[0];
  } else return a;
  var o, h = e.dropShadow ? e.dropShadowDistance : 0, l = e.padding || 0, u = i.width / r - h - l * 2, c = i.height / r - h - l * 2, f = a.slice(), p = e.fillGradientStops.slice();
  if (!p.length)
    for (var v = f.length + 1, m = 1; m < v; ++m)
      p.push(m / v);
  if (f.unshift(a[0]), p.unshift(0), f.push(a[a.length - 1]), p.push(1), e.fillGradientType === yi.LINEAR_VERTICAL) {
    o = t.createLinearGradient(u / 2, l, u / 2, c + l);
    for (var d = 0, x = s.fontProperties.fontSize + e.strokeThickness, S = x / c, m = 0; m < n.length; m++)
      for (var C = s.lineHeight * m, D = 0; D < f.length; D++) {
        var y = 0;
        typeof p[D] == "number" ? y = p[D] : y = D / f.length;
        var b = C / c + y * S, g = Math.max(d, b);
        g = Math.min(g, 1), o.addColorStop(g, f[D]), d = g;
      }
  } else {
    o = t.createLinearGradient(l, c / 2, u + l, c / 2);
    for (var B = f.length + 1, R = 1, m = 0; m < f.length; m++) {
      var L = void 0;
      typeof p[m] == "number" ? L = p[m] : L = R / B, o.addColorStop(L, f[m]), R++;
    }
  }
  return o;
}
function Ny(i, t, e, r, n, s, a) {
  var o = e.text, h = e.fontProperties;
  t.translate(r, n), t.scale(s, s);
  var l = a.strokeThickness / 2, u = -(a.strokeThickness / 2);
  if (t.font = a.toFontString(), t.lineWidth = a.strokeThickness, t.textBaseline = a.textBaseline, t.lineJoin = a.lineJoin, t.miterLimit = a.miterLimit, t.fillStyle = By(i, t, a, s, [o], e), t.strokeStyle = a.stroke, a.dropShadow) {
    var c = a.dropShadowColor, f = Yr(typeof c == "number" ? c : Pu(c)), p = a.dropShadowBlur * s, v = a.dropShadowDistance * s;
    t.shadowColor = "rgba(" + f[0] * 255 + "," + f[1] * 255 + "," + f[2] * 255 + "," + a.dropShadowAlpha + ")", t.shadowBlur = p, t.shadowOffsetX = Math.cos(a.dropShadowAngle) * v, t.shadowOffsetY = Math.sin(a.dropShadowAngle) * v;
  } else
    t.shadowColor = "black", t.shadowBlur = 0, t.shadowOffsetX = 0, t.shadowOffsetY = 0;
  a.stroke && a.strokeThickness && t.strokeText(o, l, u + e.lineHeight - h.descent), a.fill && t.fillText(o, l, u + e.lineHeight - h.descent), t.setTransform(1, 0, 0, 1, 0, 0), t.fillStyle = "rgba(0, 0, 0, 0)";
}
function sc(i) {
  return Array.from ? Array.from(i) : i.split("");
}
function Uy(i) {
  typeof i == "string" && (i = [i]);
  for (var t = [], e = 0, r = i.length; e < r; e++) {
    var n = i[e];
    if (Array.isArray(n)) {
      if (n.length !== 2)
        throw new Error("[BitmapFont]: Invalid character range length, expecting 2 got " + n.length + ".");
      var s = n[0].charCodeAt(0), a = n[1].charCodeAt(0);
      if (a < s)
        throw new Error("[BitmapFont]: Invalid character range.");
      for (var o = s, h = a; o <= h; o++)
        t.push(String.fromCharCode(o));
    } else
      t.push.apply(t, sc(n));
  }
  if (t.length === 0)
    throw new Error("[BitmapFont]: Empty set when resolving characters.");
  return t;
}
function fn(i) {
  return i.codePointAt ? i.codePointAt(0) : i.charCodeAt(0);
}
var $e = (
  /** @class */
  (function() {
    function i(t, e, r) {
      var n, s, a = t.info[0], o = t.common[0], h = t.page[0], l = t.distanceField[0], u = bn(h.file), c = {};
      this._ownsTextures = r, this.font = a.face, this.size = a.size, this.lineHeight = o.lineHeight / u, this.chars = {}, this.pageTextures = c;
      for (var f = 0; f < t.page.length; f++) {
        var p = t.page[f], v = p.id, m = p.file;
        c[v] = e instanceof Array ? e[f] : e[m], l != null && l.fieldType && l.fieldType !== "none" && (c[v].baseTexture.alphaMode = ge.NO_PREMULTIPLIED_ALPHA, c[v].baseTexture.mipmap = ee.OFF);
      }
      for (var f = 0; f < t.char.length; f++) {
        var d = t.char[f], v = d.id, x = d.page, S = t.char[f], C = S.x, D = S.y, y = S.width, b = S.height, g = S.xoffset, B = S.yoffset, R = S.xadvance;
        C /= u, D /= u, y /= u, b /= u, g /= u, B /= u, R /= u;
        var L = new vt(C + c[x].frame.x / u, D + c[x].frame.y / u, y, b);
        this.chars[v] = {
          xOffset: g,
          yOffset: B,
          xAdvance: R,
          kerning: {},
          texture: new lt(c[x].baseTexture, L),
          page: x
        };
      }
      for (var f = 0; f < t.kerning.length; f++) {
        var U = t.kerning[f], N = U.first, G = U.second, z = U.amount;
        N /= u, G /= u, z /= u, this.chars[G] && (this.chars[G].kerning[N] = z);
      }
      this.distanceFieldRange = l == null ? void 0 : l.distanceRange, this.distanceFieldType = (s = (n = l == null ? void 0 : l.fieldType) === null || n === void 0 ? void 0 : n.toLowerCase()) !== null && s !== void 0 ? s : "none";
    }
    return i.prototype.destroy = function() {
      for (var t in this.chars)
        this.chars[t].texture.destroy(), this.chars[t].texture = null;
      for (var t in this.pageTextures)
        this._ownsTextures && this.pageTextures[t].destroy(!0), this.pageTextures[t] = null;
      this.chars = null, this.pageTextures = null;
    }, i.install = function(t, e, r) {
      var n;
      if (t instanceof Cn)
        n = t;
      else {
        var s = nc(t);
        if (!s)
          throw new Error("Unrecognized data format for font.");
        n = s.parse(t);
      }
      e instanceof lt && (e = [e]);
      var a = new i(n, e, r);
      return i.available[a.font] = a, a;
    }, i.uninstall = function(t) {
      var e = i.available[t];
      if (!e)
        throw new Error("No font found named '" + t + "'");
      e.destroy(), delete i.available[t];
    }, i.from = function(t, e, r) {
      if (!t)
        throw new Error("[BitmapFont] Property `name` is required.");
      var n = Object.assign({}, i.defaultOptions, r), s = n.chars, a = n.padding, o = n.resolution, h = n.textureWidth, l = n.textureHeight, u = Uy(s), c = e instanceof Wr ? e : new Wr(e), f = h, p = new Cn();
      p.info[0] = {
        face: c.fontFamily,
        size: c.fontSize
      }, p.common[0] = {
        lineHeight: c.fontSize
      };
      for (var v = 0, m = 0, d, x, S, C = 0, D = [], y = 0; y < u.length; y++) {
        d || (d = it.ADAPTER.createCanvas(), d.width = h, d.height = l, x = d.getContext("2d"), S = new pt(d, { resolution: o }), D.push(new lt(S)), p.page.push({
          id: D.length - 1,
          file: ""
        }));
        var b = u[y], g = Oe.measureText(b, c, !1, d), B = g.width, R = Math.ceil(g.height), L = Math.ceil((c.fontStyle === "italic" ? 2 : 1) * B);
        if (m >= l - R * o) {
          if (m === 0)
            throw new Error("[BitmapFont] textureHeight " + l + "px is too small " + ("(fontFamily: '" + c.fontFamily + "', fontSize: " + c.fontSize + "px, char: '" + b + "')"));
          --y, d = null, x = null, S = null, m = 0, v = 0, C = 0;
          continue;
        }
        if (C = Math.max(R + g.fontProperties.descent, C), L * o + v >= f) {
          if (v === 0)
            throw new Error("[BitmapFont] textureWidth " + h + "px is too small " + ("(fontFamily: '" + c.fontFamily + "', fontSize: " + c.fontSize + "px, char: '" + b + "')"));
          --y, m += C * o, m = Math.ceil(m), v = 0, C = 0;
          continue;
        }
        Ny(d, x, g, v, m, o, c);
        var U = fn(g.text);
        p.char.push({
          id: U,
          page: D.length - 1,
          x: v / o,
          y: m / o,
          width: L,
          height: R,
          xoffset: 0,
          yoffset: 0,
          xadvance: Math.ceil(B - (c.dropShadow ? c.dropShadowDistance : 0) - (c.stroke ? c.strokeThickness : 0))
        }), v += (L + 2 * a) * o, v = Math.ceil(v);
      }
      if (!(r != null && r.skipKerning))
        for (var y = 0, N = u.length; y < N; y++)
          for (var G = u[y], z = 0; z < N; z++) {
            var X = u[z], T = x.measureText(G).width, M = x.measureText(X).width, P = x.measureText(G + X).width, O = P - (T + M);
            O && p.kerning.push({
              first: fn(G),
              second: fn(X),
              amount: O
            });
          }
      var E = new i(p, D, !0);
      return i.available[t] !== void 0 && i.uninstall(t), i.available[t] = E, E;
    }, i.ALPHA = [["a", "z"], ["A", "Z"], " "], i.NUMERIC = [["0", "9"]], i.ALPHANUMERIC = [["a", "z"], ["A", "Z"], ["0", "9"], " "], i.ASCII = [[" ", "~"]], i.defaultOptions = {
      resolution: 1,
      textureWidth: 512,
      textureHeight: 512,
      padding: 4,
      chars: i.ALPHANUMERIC
    }, i.available = {}, i;
  })()
), ky = `// Pixi texture info\r
varying vec2 vTextureCoord;\r
uniform sampler2D uSampler;\r
\r
// Tint\r
uniform vec4 uColor;\r
\r
// on 2D applications fwidth is screenScale / glyphAtlasScale * distanceFieldRange\r
uniform float uFWidth;\r
\r
void main(void) {\r
\r
  // To stack MSDF and SDF we need a non-pre-multiplied-alpha texture.\r
  vec4 texColor = texture2D(uSampler, vTextureCoord);\r
\r
  // MSDF\r
  float median = texColor.r + texColor.g + texColor.b -\r
                  min(texColor.r, min(texColor.g, texColor.b)) -\r
                  max(texColor.r, max(texColor.g, texColor.b));\r
  // SDF\r
  median = min(median, texColor.a);\r
\r
  float screenPxDistance = uFWidth * (median - 0.5);\r
  float alpha = clamp(screenPxDistance + 0.5, 0.0, 1.0);\r
  if (median < 0.01) {\r
    alpha = 0.0;\r
  } else if (median > 0.99) {\r
    alpha = 1.0;\r
  }\r
\r
  // NPM Textures, NPM outputs\r
  gl_FragColor = vec4(uColor.rgb, uColor.a * alpha);\r
\r
}\r
`, Gy = `// Mesh material default fragment\r
attribute vec2 aVertexPosition;\r
attribute vec2 aTextureCoord;\r
\r
uniform mat3 projectionMatrix;\r
uniform mat3 translationMatrix;\r
uniform mat3 uTextureMatrix;\r
\r
varying vec2 vTextureCoord;\r
\r
void main(void)\r
{\r
    gl_Position = vec4((projectionMatrix * translationMatrix * vec3(aVertexPosition, 1.0)).xy, 0.0, 1.0);\r
\r
    vTextureCoord = (uTextureMatrix * vec3(aTextureCoord, 1.0)).xy;\r
}\r
`, kl = [], Gl = [], Xl = [];
(function(i) {
  Dy(t, i);
  function t(e, r) {
    r === void 0 && (r = {});
    var n = i.call(this) || this;
    n._tint = 16777215;
    var s = Object.assign({}, t.styleDefaults, r), a = s.align, o = s.tint, h = s.maxWidth, l = s.letterSpacing, u = s.fontName, c = s.fontSize;
    if (!$e.available[u])
      throw new Error('Missing BitmapFont "' + u + '"');
    return n._activePagesMeshData = [], n._textWidth = 0, n._textHeight = 0, n._align = a, n._tint = o, n._font = void 0, n._fontName = u, n._fontSize = c, n.text = e, n._maxWidth = h, n._maxLineHeight = 0, n._letterSpacing = l, n._anchor = new Tr(function() {
      n.dirty = !0;
    }, n, 0, 0), n._roundPixels = it.ROUND_PIXELS, n.dirty = !0, n._resolution = it.RESOLUTION, n._autoResolution = !0, n._textureCache = {}, n;
  }
  return t.prototype.updateText = function() {
    for (var e, r = $e.available[this._fontName], n = this.fontSize, s = n / r.size, a = new bt(), o = [], h = [], l = [], u = this._text.replace(/(?:\r\n|\r)/g, `
`) || " ", c = sc(u), f = this._maxWidth * r.size / n, p = r.distanceFieldType === "none" ? kl : Gl, v = null, m = 0, d = 0, x = 0, S = -1, C = 0, D = 0, y = 0, b = 0, g = 0; g < c.length; g++) {
      var B = c[g], R = fn(B);
      if (/(?:\s)/.test(B) && (S = g, C = m, b++), B === "\r" || B === `
`) {
        h.push(m), l.push(-1), d = Math.max(d, m), ++x, ++D, a.x = 0, a.y += r.lineHeight, v = null, b = 0;
        continue;
      }
      var L = r.chars[R];
      if (L) {
        v && L.kerning[v] && (a.x += L.kerning[v]);
        var U = Xl.pop() || {
          texture: lt.EMPTY,
          line: 0,
          charCode: 0,
          prevSpaces: 0,
          position: new bt()
        };
        U.texture = L.texture, U.line = x, U.charCode = R, U.position.x = a.x + L.xOffset + this._letterSpacing / 2, U.position.y = a.y + L.yOffset, U.prevSpaces = b, o.push(U), m = U.position.x + Math.max(L.xAdvance - L.xOffset, L.texture.orig.width), a.x += L.xAdvance + this._letterSpacing, y = Math.max(y, L.yOffset + L.texture.height), v = R, S !== -1 && f > 0 && a.x > f && (++D, Vr(o, 1 + S - D, 1 + g - S), g = S, S = -1, h.push(C), l.push(o.length > 0 ? o[o.length - 1].prevSpaces : 0), d = Math.max(d, C), x++, a.x = 0, a.y += r.lineHeight, v = null, b = 0);
      }
    }
    var N = c[c.length - 1];
    N !== "\r" && N !== `
` && (/(?:\s)/.test(N) && (m = C), h.push(m), d = Math.max(d, m), l.push(-1));
    for (var G = [], g = 0; g <= x; g++) {
      var z = 0;
      this._align === "right" ? z = d - h[g] : this._align === "center" ? z = (d - h[g]) / 2 : this._align === "justify" && (z = l[g] < 0 ? 0 : (d - h[g]) / l[g]), G.push(z);
    }
    var X = o.length, T = {}, M = [], P = this._activePagesMeshData;
    p.push.apply(p, P);
    for (var g = 0; g < X; g++) {
      var O = o[g].texture, E = O.baseTexture.uid;
      if (!T[E]) {
        var _ = p.pop();
        if (!_) {
          var A = new Dn(), w = void 0, k = void 0;
          r.distanceFieldType === "none" ? (w = new bi(lt.EMPTY), k = ht.NORMAL) : (w = new bi(lt.EMPTY, { program: Pi.from(Gy, ky), uniforms: { uFWidth: 0 } }), k = ht.NORMAL_NPM);
          var V = new xi(A, w);
          V.blendMode = k, _ = {
            index: 0,
            indexCount: 0,
            vertexCount: 0,
            uvsCount: 0,
            total: 0,
            mesh: V,
            vertices: null,
            uvs: null,
            indices: null
          };
        }
        _.index = 0, _.indexCount = 0, _.vertexCount = 0, _.uvsCount = 0, _.total = 0;
        var Y = this._textureCache;
        Y[E] = Y[E] || new lt(O.baseTexture), _.mesh.texture = Y[E], _.mesh.tint = this._tint, M.push(_), T[E] = _;
      }
      T[E].total++;
    }
    for (var g = 0; g < P.length; g++)
      M.indexOf(P[g]) === -1 && this.removeChild(P[g].mesh);
    for (var g = 0; g < M.length; g++)
      M[g].mesh.parent !== this && this.addChild(M[g].mesh);
    this._activePagesMeshData = M;
    for (var g in T) {
      var _ = T[g], W = _.total;
      if (!(((e = _.indices) === null || e === void 0 ? void 0 : e.length) > 6 * W) || _.vertices.length < xi.BATCHABLE_SIZE * 2)
        _.vertices = new Float32Array(8 * W), _.uvs = new Float32Array(8 * W), _.indices = new Uint16Array(6 * W);
      else
        for (var $ = _.total, J = _.vertices, j = $ * 4 * 2; j < J.length; j++)
          J[j] = 0;
      _.mesh.size = 6 * W;
    }
    for (var g = 0; g < X; g++) {
      var B = o[g], Q = B.position.x + G[B.line] * (this._align === "justify" ? B.prevSpaces : 1);
      this._roundPixels && (Q = Math.round(Q));
      var tt = Q * s, q = B.position.y * s, O = B.texture, Z = T[O.baseTexture.uid], et = O.frame, rt = O._uvs, st = Z.index++;
      Z.indices[st * 6 + 0] = 0 + st * 4, Z.indices[st * 6 + 1] = 1 + st * 4, Z.indices[st * 6 + 2] = 2 + st * 4, Z.indices[st * 6 + 3] = 0 + st * 4, Z.indices[st * 6 + 4] = 2 + st * 4, Z.indices[st * 6 + 5] = 3 + st * 4, Z.vertices[st * 8 + 0] = tt, Z.vertices[st * 8 + 1] = q, Z.vertices[st * 8 + 2] = tt + et.width * s, Z.vertices[st * 8 + 3] = q, Z.vertices[st * 8 + 4] = tt + et.width * s, Z.vertices[st * 8 + 5] = q + et.height * s, Z.vertices[st * 8 + 6] = tt, Z.vertices[st * 8 + 7] = q + et.height * s, Z.uvs[st * 8 + 0] = rt.x0, Z.uvs[st * 8 + 1] = rt.y0, Z.uvs[st * 8 + 2] = rt.x1, Z.uvs[st * 8 + 3] = rt.y1, Z.uvs[st * 8 + 4] = rt.x2, Z.uvs[st * 8 + 5] = rt.y2, Z.uvs[st * 8 + 6] = rt.x3, Z.uvs[st * 8 + 7] = rt.y3;
    }
    this._textWidth = d * s, this._textHeight = (a.y + r.lineHeight) * s;
    for (var g in T) {
      var _ = T[g];
      if (this.anchor.x !== 0 || this.anchor.y !== 0)
        for (var wt = 0, qt = this._textWidth * this.anchor.x, Kt = this._textHeight * this.anchor.y, $t = 0; $t < _.total; $t++)
          _.vertices[wt++] -= qt, _.vertices[wt++] -= Kt, _.vertices[wt++] -= qt, _.vertices[wt++] -= Kt, _.vertices[wt++] -= qt, _.vertices[wt++] -= Kt, _.vertices[wt++] -= qt, _.vertices[wt++] -= Kt;
      this._maxLineHeight = y * s;
      var ye = _.mesh.geometry.getBuffer("aVertexPosition"), De = _.mesh.geometry.getBuffer("aTextureCoord"), jt = _.mesh.geometry.getIndex();
      ye.data = _.vertices, De.data = _.uvs, jt.data = _.indices, ye.update(), De.update(), jt.update();
    }
    for (var g = 0; g < o.length; g++)
      Xl.push(o[g]);
    this._font = r, this.dirty = !1;
  }, t.prototype.updateTransform = function() {
    this.validate(), this.containerUpdateTransform();
  }, t.prototype._render = function(e) {
    this._autoResolution && this._resolution !== e.resolution && (this._resolution = e.resolution, this.dirty = !0);
    var r = $e.available[this._fontName], n = r.distanceFieldRange, s = r.distanceFieldType, a = r.size;
    if (s !== "none")
      for (var o = this.worldTransform, h = o.a, l = o.b, u = o.c, c = o.d, f = Math.sqrt(h * h + l * l), p = Math.sqrt(u * u + c * c), v = (Math.abs(f) + Math.abs(p)) / 2, m = this.fontSize / a, d = 0, x = this._activePagesMeshData; d < x.length; d++) {
        var S = x[d];
        S.mesh.shader.uniforms.uFWidth = v * n * m * this._resolution;
      }
    i.prototype._render.call(this, e);
  }, t.prototype.getLocalBounds = function() {
    return this.validate(), i.prototype.getLocalBounds.call(this);
  }, t.prototype.validate = function() {
    var e = $e.available[this._fontName];
    if (!e)
      throw new Error('Missing BitmapFont "' + this._fontName + '"');
    this._font !== e && (this.dirty = !0), this.dirty && this.updateText();
  }, Object.defineProperty(t.prototype, "tint", {
    /**
     * The tint of the BitmapText object.
     * @default 0xffffff
     */
    get: function() {
      return this._tint;
    },
    set: function(e) {
      if (this._tint !== e) {
        this._tint = e;
        for (var r = 0; r < this._activePagesMeshData.length; r++)
          this._activePagesMeshData[r].mesh.tint = e;
      }
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "align", {
    /**
     * The alignment of the BitmapText object.
     * @member {string}
     * @default 'left'
     */
    get: function() {
      return this._align;
    },
    set: function(e) {
      this._align !== e && (this._align = e, this.dirty = !0);
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "fontName", {
    /** The name of the BitmapFont. */
    get: function() {
      return this._fontName;
    },
    set: function(e) {
      if (!$e.available[e])
        throw new Error('Missing BitmapFont "' + e + '"');
      this._fontName !== e && (this._fontName = e, this.dirty = !0);
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "fontSize", {
    /** The size of the font to display. */
    get: function() {
      var e;
      return (e = this._fontSize) !== null && e !== void 0 ? e : $e.available[this._fontName].size;
    },
    set: function(e) {
      this._fontSize !== e && (this._fontSize = e, this.dirty = !0);
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "anchor", {
    /**
     * The anchor sets the origin point of the text.
     *
     * The default is `(0,0)`, this means the text's origin is the top left.
     *
     * Setting the anchor to `(0.5,0.5)` means the text's origin is centered.
     *
     * Setting the anchor to `(1,1)` would mean the text's origin point will be the bottom right corner.
     */
    get: function() {
      return this._anchor;
    },
    set: function(e) {
      typeof e == "number" ? this._anchor.set(e) : this._anchor.copyFrom(e);
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "text", {
    /** The text of the BitmapText object. */
    get: function() {
      return this._text;
    },
    set: function(e) {
      e = String(e ?? ""), this._text !== e && (this._text = e, this.dirty = !0);
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "maxWidth", {
    /**
     * The max width of this bitmap text in pixels. If the text provided is longer than the
     * value provided, line breaks will be automatically inserted in the last whitespace.
     * Disable by setting the value to 0.
     */
    get: function() {
      return this._maxWidth;
    },
    set: function(e) {
      this._maxWidth !== e && (this._maxWidth = e, this.dirty = !0);
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "maxLineHeight", {
    /**
     * The max line height. This is useful when trying to use the total height of the Text,
     * i.e. when trying to vertically align.
     * @readonly
     */
    get: function() {
      return this.validate(), this._maxLineHeight;
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "textWidth", {
    /**
     * The width of the overall text, different from fontSize,
     * which is defined in the style object.
     * @readonly
     */
    get: function() {
      return this.validate(), this._textWidth;
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "letterSpacing", {
    /** Additional space between characters. */
    get: function() {
      return this._letterSpacing;
    },
    set: function(e) {
      this._letterSpacing !== e && (this._letterSpacing = e, this.dirty = !0);
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "roundPixels", {
    /**
     * If true PixiJS will Math.floor() x/y values when rendering, stopping pixel interpolation.
     * Advantages can include sharper image quality (like text) and faster rendering on canvas.
     * The main disadvantage is movement of objects may appear less smooth.
     * To set the global default, change {@link PIXI.settings.ROUND_PIXELS}
     * @default PIXI.settings.ROUND_PIXELS
     */
    get: function() {
      return this._roundPixels;
    },
    set: function(e) {
      e !== this._roundPixels && (this._roundPixels = e, this.dirty = !0);
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "textHeight", {
    /**
     * The height of the overall text, different from fontSize,
     * which is defined in the style object.
     * @readonly
     */
    get: function() {
      return this.validate(), this._textHeight;
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "resolution", {
    /**
     * The resolution / device pixel ratio of the canvas.
     *
     * This is set to automatically match the renderer resolution by default, but can be overridden by setting manually.
     * @default 1
     */
    get: function() {
      return this._resolution;
    },
    set: function(e) {
      this._autoResolution = !1, this._resolution !== e && (this._resolution = e, this.dirty = !0);
    },
    enumerable: !1,
    configurable: !0
  }), t.prototype.destroy = function(e) {
    var r = this._textureCache, n = $e.available[this._fontName], s = n.distanceFieldType === "none" ? kl : Gl;
    s.push.apply(s, this._activePagesMeshData);
    for (var a = 0, o = this._activePagesMeshData; a < o.length; a++) {
      var h = o[a];
      this.removeChild(h.mesh);
    }
    this._activePagesMeshData = [], s.filter(function(c) {
      return r[c.mesh.texture.baseTexture.uid];
    }).forEach(function(c) {
      c.mesh.texture = lt.EMPTY;
    });
    for (var l in r) {
      var u = r[l];
      u.destroy(), delete r[l];
    }
    this._font = null, this._textureCache = null, i.prototype.destroy.call(this, e);
  }, t.styleDefaults = {
    align: "left",
    tint: 16777215,
    maxWidth: 0,
    letterSpacing: 0
  }, t;
})(_e);
var Xy = (
  /** @class */
  (function() {
    function i() {
    }
    return i.add = function() {
      Ot.setExtensionXhrType("fnt", Ot.XHR_RESPONSE_TYPE.TEXT);
    }, i.use = function(t, e) {
      var r = nc(t.data);
      if (!r) {
        e();
        return;
      }
      for (var n = i.getBaseUrl(this, t), s = r.parse(t.data), a = {}, o = function(m) {
        a[m.metadata.pageFile] = m.texture, Object.keys(a).length === s.page.length && (t.bitmapFont = $e.install(s, a, !0), e());
      }, h = 0; h < s.page.length; ++h) {
        var l = s.page[h].file, u = n + l, c = !1;
        for (var f in this.resources) {
          var p = this.resources[f];
          if (p.url === u) {
            p.metadata.pageFile = l, p.texture ? o(p) : p.onAfterMiddleware.add(o), c = !0;
            break;
          }
        }
        if (!c) {
          var v = {
            crossOrigin: t.crossOrigin,
            loadType: Ot.LOAD_TYPE.IMAGE,
            metadata: Object.assign({ pageFile: l }, t.metadata.imageMetadata),
            parentResource: t
          };
          this.add(u, v, o);
        }
      }
    }, i.getBaseUrl = function(t, e) {
      var r = e.isDataUrl ? "" : i.dirname(e.url);
      return e.isDataUrl && (r === "." && (r = ""), t.baseUrl && r && t.baseUrl.charAt(t.baseUrl.length - 1) === "/" && (r += "/")), r = r.replace(t.baseUrl, ""), r && r.charAt(r.length - 1) !== "/" && (r += "/"), r;
    }, i.dirname = function(t) {
      var e = t.replace(/\\/g, "/").replace(/\/$/, "").replace(/\/[^\/]*$/, "");
      return e === t ? "." : e === "" ? "/" : e;
    }, i.extension = _t.Loader, i;
  })()
);
/*!
 * @pixi/filter-alpha - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/filter-alpha is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Ya = function(i, t) {
  return Ya = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Ya(i, t);
};
function Vy(i, t) {
  Ya(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var Hy = `varying vec2 vTextureCoord;

uniform sampler2D uSampler;
uniform float uAlpha;

void main(void)
{
   gl_FragColor = texture2D(uSampler, vTextureCoord) * uAlpha;
}
`;
(function(i) {
  Vy(t, i);
  function t(e) {
    e === void 0 && (e = 1);
    var r = i.call(this, Bg, Hy, { uAlpha: 1 }) || this;
    return r.alpha = e, r;
  }
  return Object.defineProperty(t.prototype, "alpha", {
    /**
     * Coefficient for alpha multiplication
     * @default 1
     */
    get: function() {
      return this.uniforms.uAlpha;
    },
    set: function(e) {
      this.uniforms.uAlpha = e;
    },
    enumerable: !1,
    configurable: !0
  }), t;
})(nr);
/*!
 * @pixi/filter-blur - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/filter-blur is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Wa = function(i, t) {
  return Wa = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Wa(i, t);
};
function ac(i, t) {
  Wa(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var jy = `
    attribute vec2 aVertexPosition;

    uniform mat3 projectionMatrix;

    uniform float strength;

    varying vec2 vBlurTexCoords[%size%];

    uniform vec4 inputSize;
    uniform vec4 outputFrame;

    vec4 filterVertexPosition( void )
    {
        vec2 position = aVertexPosition * max(outputFrame.zw, vec2(0.)) + outputFrame.xy;

        return vec4((projectionMatrix * vec3(position, 1.0)).xy, 0.0, 1.0);
    }

    vec2 filterTextureCoord( void )
    {
        return aVertexPosition * (outputFrame.zw * inputSize.zw);
    }

    void main(void)
    {
        gl_Position = filterVertexPosition();

        vec2 textureCoord = filterTextureCoord();
        %blur%
    }`;
function zy(i, t) {
  var e = Math.ceil(i / 2), r = jy, n = "", s;
  t ? s = "vBlurTexCoords[%index%] =  textureCoord + vec2(%sampleIndex% * strength, 0.0);" : s = "vBlurTexCoords[%index%] =  textureCoord + vec2(0.0, %sampleIndex% * strength);";
  for (var a = 0; a < i; a++) {
    var o = s.replace("%index%", a.toString());
    o = o.replace("%sampleIndex%", a - (e - 1) + ".0"), n += o, n += `
`;
  }
  return r = r.replace("%blur%", n), r = r.replace("%size%", i.toString()), r;
}
var Yy = {
  5: [0.153388, 0.221461, 0.250301],
  7: [0.071303, 0.131514, 0.189879, 0.214607],
  9: [0.028532, 0.067234, 0.124009, 0.179044, 0.20236],
  11: [93e-4, 0.028002, 0.065984, 0.121703, 0.175713, 0.198596],
  13: [2406e-6, 9255e-6, 0.027867, 0.065666, 0.121117, 0.174868, 0.197641],
  15: [489e-6, 2403e-6, 9246e-6, 0.02784, 0.065602, 0.120999, 0.174697, 0.197448]
}, Wy = [
  "varying vec2 vBlurTexCoords[%size%];",
  "uniform sampler2D uSampler;",
  "void main(void)",
  "{",
  "    gl_FragColor = vec4(0.0);",
  "    %blur%",
  "}"
].join(`
`);
function qy(i) {
  for (var t = Yy[i], e = t.length, r = Wy, n = "", s = "gl_FragColor += texture2D(uSampler, vBlurTexCoords[%index%]) * %value%;", a, o = 0; o < i; o++) {
    var h = s.replace("%index%", o.toString());
    a = o, o >= e && (a = i - o - 1), h = h.replace("%value%", t[a].toString()), n += h, n += `
`;
  }
  return r = r.replace("%blur%", n), r = r.replace("%size%", i.toString()), r;
}
var Vl = (
  /** @class */
  (function(i) {
    ac(t, i);
    function t(e, r, n, s, a) {
      r === void 0 && (r = 8), n === void 0 && (n = 4), s === void 0 && (s = it.FILTER_RESOLUTION), a === void 0 && (a = 5);
      var o = this, h = zy(a, e), l = qy(a);
      return o = i.call(
        this,
        // vertex shader
        h,
        // fragment shader
        l
      ) || this, o.horizontal = e, o.resolution = s, o._quality = 0, o.quality = n, o.blur = r, o;
    }
    return t.prototype.apply = function(e, r, n, s) {
      if (n ? this.horizontal ? this.uniforms.strength = 1 / n.width * (n.width / r.width) : this.uniforms.strength = 1 / n.height * (n.height / r.height) : this.horizontal ? this.uniforms.strength = 1 / e.renderer.width * (e.renderer.width / r.width) : this.uniforms.strength = 1 / e.renderer.height * (e.renderer.height / r.height), this.uniforms.strength *= this.strength, this.uniforms.strength /= this.passes, this.passes === 1)
        e.applyFilter(this, r, n, s);
      else {
        var a = e.getFilterTexture(), o = e.renderer, h = r, l = a;
        this.state.blend = !1, e.applyFilter(this, h, l, pe.CLEAR);
        for (var u = 1; u < this.passes - 1; u++) {
          e.bindAndClear(h, pe.BLIT), this.uniforms.uSampler = l;
          var c = l;
          l = h, h = c, o.shader.bind(this), o.geometry.draw(5);
        }
        this.state.blend = !0, e.applyFilter(this, l, n, s), e.returnFilterTexture(a);
      }
    }, Object.defineProperty(t.prototype, "blur", {
      /**
       * Sets the strength of both the blur.
       * @default 16
       */
      get: function() {
        return this.strength;
      },
      set: function(e) {
        this.padding = 1 + Math.abs(e) * 2, this.strength = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "quality", {
      /**
       * Sets the quality of the blur by modifying the number of passes. More passes means higher
       * quality bluring but the lower the performance.
       * @default 4
       */
      get: function() {
        return this._quality;
      },
      set: function(e) {
        this._quality = e, this.passes = e;
      },
      enumerable: !1,
      configurable: !0
    }), t;
  })(nr)
);
(function(i) {
  ac(t, i);
  function t(e, r, n, s) {
    e === void 0 && (e = 8), r === void 0 && (r = 4), n === void 0 && (n = it.FILTER_RESOLUTION), s === void 0 && (s = 5);
    var a = i.call(this) || this;
    return a.blurXFilter = new Vl(!0, e, r, n, s), a.blurYFilter = new Vl(!1, e, r, n, s), a.resolution = n, a.quality = r, a.blur = e, a.repeatEdgePixels = !1, a;
  }
  return t.prototype.apply = function(e, r, n, s) {
    var a = Math.abs(this.blurXFilter.strength), o = Math.abs(this.blurYFilter.strength);
    if (a && o) {
      var h = e.getFilterTexture();
      this.blurXFilter.apply(e, r, h, pe.CLEAR), this.blurYFilter.apply(e, h, n, s), e.returnFilterTexture(h);
    } else o ? this.blurYFilter.apply(e, r, n, s) : this.blurXFilter.apply(e, r, n, s);
  }, t.prototype.updatePadding = function() {
    this._repeatEdgePixels ? this.padding = 0 : this.padding = Math.max(Math.abs(this.blurXFilter.strength), Math.abs(this.blurYFilter.strength)) * 2;
  }, Object.defineProperty(t.prototype, "blur", {
    /**
     * Sets the strength of both the blurX and blurY properties simultaneously
     * @default 2
     */
    get: function() {
      return this.blurXFilter.blur;
    },
    set: function(e) {
      this.blurXFilter.blur = this.blurYFilter.blur = e, this.updatePadding();
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "quality", {
    /**
     * Sets the number of passes for blur. More passes means higher quality bluring.
     * @default 1
     */
    get: function() {
      return this.blurXFilter.quality;
    },
    set: function(e) {
      this.blurXFilter.quality = this.blurYFilter.quality = e;
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "blurX", {
    /**
     * Sets the strength of the blurX property
     * @default 2
     */
    get: function() {
      return this.blurXFilter.blur;
    },
    set: function(e) {
      this.blurXFilter.blur = e, this.updatePadding();
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "blurY", {
    /**
     * Sets the strength of the blurY property
     * @default 2
     */
    get: function() {
      return this.blurYFilter.blur;
    },
    set: function(e) {
      this.blurYFilter.blur = e, this.updatePadding();
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "blendMode", {
    /**
     * Sets the blendmode of the filter
     * @default PIXI.BLEND_MODES.NORMAL
     */
    get: function() {
      return this.blurYFilter.blendMode;
    },
    set: function(e) {
      this.blurYFilter.blendMode = e;
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "repeatEdgePixels", {
    /**
     * If set to true the edge of the target will be clamped
     * @default false
     */
    get: function() {
      return this._repeatEdgePixels;
    },
    set: function(e) {
      this._repeatEdgePixels = e, this.updatePadding();
    },
    enumerable: !1,
    configurable: !0
  }), t;
})(nr);
/*!
 * @pixi/filter-color-matrix - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/filter-color-matrix is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var qa = function(i, t) {
  return qa = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, qa(i, t);
};
function $y(i, t) {
  qa(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var Zy = `varying vec2 vTextureCoord;
uniform sampler2D uSampler;
uniform float m[20];
uniform float uAlpha;

void main(void)
{
    vec4 c = texture2D(uSampler, vTextureCoord);

    if (uAlpha == 0.0) {
        gl_FragColor = c;
        return;
    }

    // Un-premultiply alpha before applying the color matrix. See issue #3539.
    if (c.a > 0.0) {
      c.rgb /= c.a;
    }

    vec4 result;

    result.r = (m[0] * c.r);
        result.r += (m[1] * c.g);
        result.r += (m[2] * c.b);
        result.r += (m[3] * c.a);
        result.r += m[4];

    result.g = (m[5] * c.r);
        result.g += (m[6] * c.g);
        result.g += (m[7] * c.b);
        result.g += (m[8] * c.a);
        result.g += m[9];

    result.b = (m[10] * c.r);
       result.b += (m[11] * c.g);
       result.b += (m[12] * c.b);
       result.b += (m[13] * c.a);
       result.b += m[14];

    result.a = (m[15] * c.r);
       result.a += (m[16] * c.g);
       result.a += (m[17] * c.b);
       result.a += (m[18] * c.a);
       result.a += m[19];

    vec3 rgb = mix(c.rgb, result.rgb, uAlpha);

    // Premultiply alpha again.
    rgb *= result.a;

    gl_FragColor = vec4(rgb, result.a);
}
`, Hl = (
  /** @class */
  (function(i) {
    $y(t, i);
    function t() {
      var e = this, r = {
        m: new Float32Array([
          1,
          0,
          0,
          0,
          0,
          0,
          1,
          0,
          0,
          0,
          0,
          0,
          1,
          0,
          0,
          0,
          0,
          0,
          1,
          0
        ]),
        uAlpha: 1
      };
      return e = i.call(this, Yu, Zy, r) || this, e.alpha = 1, e;
    }
    return t.prototype._loadMatrix = function(e, r) {
      r === void 0 && (r = !1);
      var n = e;
      r && (this._multiply(n, this.uniforms.m, e), n = this._colorMatrix(n)), this.uniforms.m = n;
    }, t.prototype._multiply = function(e, r, n) {
      return e[0] = r[0] * n[0] + r[1] * n[5] + r[2] * n[10] + r[3] * n[15], e[1] = r[0] * n[1] + r[1] * n[6] + r[2] * n[11] + r[3] * n[16], e[2] = r[0] * n[2] + r[1] * n[7] + r[2] * n[12] + r[3] * n[17], e[3] = r[0] * n[3] + r[1] * n[8] + r[2] * n[13] + r[3] * n[18], e[4] = r[0] * n[4] + r[1] * n[9] + r[2] * n[14] + r[3] * n[19] + r[4], e[5] = r[5] * n[0] + r[6] * n[5] + r[7] * n[10] + r[8] * n[15], e[6] = r[5] * n[1] + r[6] * n[6] + r[7] * n[11] + r[8] * n[16], e[7] = r[5] * n[2] + r[6] * n[7] + r[7] * n[12] + r[8] * n[17], e[8] = r[5] * n[3] + r[6] * n[8] + r[7] * n[13] + r[8] * n[18], e[9] = r[5] * n[4] + r[6] * n[9] + r[7] * n[14] + r[8] * n[19] + r[9], e[10] = r[10] * n[0] + r[11] * n[5] + r[12] * n[10] + r[13] * n[15], e[11] = r[10] * n[1] + r[11] * n[6] + r[12] * n[11] + r[13] * n[16], e[12] = r[10] * n[2] + r[11] * n[7] + r[12] * n[12] + r[13] * n[17], e[13] = r[10] * n[3] + r[11] * n[8] + r[12] * n[13] + r[13] * n[18], e[14] = r[10] * n[4] + r[11] * n[9] + r[12] * n[14] + r[13] * n[19] + r[14], e[15] = r[15] * n[0] + r[16] * n[5] + r[17] * n[10] + r[18] * n[15], e[16] = r[15] * n[1] + r[16] * n[6] + r[17] * n[11] + r[18] * n[16], e[17] = r[15] * n[2] + r[16] * n[7] + r[17] * n[12] + r[18] * n[17], e[18] = r[15] * n[3] + r[16] * n[8] + r[17] * n[13] + r[18] * n[18], e[19] = r[15] * n[4] + r[16] * n[9] + r[17] * n[14] + r[18] * n[19] + r[19], e;
    }, t.prototype._colorMatrix = function(e) {
      var r = new Float32Array(e);
      return r[4] /= 255, r[9] /= 255, r[14] /= 255, r[19] /= 255, r;
    }, t.prototype.brightness = function(e, r) {
      var n = [
        e,
        0,
        0,
        0,
        0,
        0,
        e,
        0,
        0,
        0,
        0,
        0,
        e,
        0,
        0,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(n, r);
    }, t.prototype.tint = function(e, r) {
      var n = e >> 16 & 255, s = e >> 8 & 255, a = e & 255, o = [
        n / 255,
        0,
        0,
        0,
        0,
        0,
        s / 255,
        0,
        0,
        0,
        0,
        0,
        a / 255,
        0,
        0,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(o, r);
    }, t.prototype.greyscale = function(e, r) {
      var n = [
        e,
        e,
        e,
        0,
        0,
        e,
        e,
        e,
        0,
        0,
        e,
        e,
        e,
        0,
        0,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(n, r);
    }, t.prototype.blackAndWhite = function(e) {
      var r = [
        0.3,
        0.6,
        0.1,
        0,
        0,
        0.3,
        0.6,
        0.1,
        0,
        0,
        0.3,
        0.6,
        0.1,
        0,
        0,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(r, e);
    }, t.prototype.hue = function(e, r) {
      e = (e || 0) / 180 * Math.PI;
      var n = Math.cos(e), s = Math.sin(e), a = Math.sqrt, o = 1 / 3, h = a(o), l = n + (1 - n) * o, u = o * (1 - n) - h * s, c = o * (1 - n) + h * s, f = o * (1 - n) + h * s, p = n + o * (1 - n), v = o * (1 - n) - h * s, m = o * (1 - n) - h * s, d = o * (1 - n) + h * s, x = n + o * (1 - n), S = [
        l,
        u,
        c,
        0,
        0,
        f,
        p,
        v,
        0,
        0,
        m,
        d,
        x,
        0,
        0,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(S, r);
    }, t.prototype.contrast = function(e, r) {
      var n = (e || 0) + 1, s = -0.5 * (n - 1), a = [
        n,
        0,
        0,
        0,
        s,
        0,
        n,
        0,
        0,
        s,
        0,
        0,
        n,
        0,
        s,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(a, r);
    }, t.prototype.saturate = function(e, r) {
      e === void 0 && (e = 0);
      var n = e * 2 / 3 + 1, s = (n - 1) * -0.5, a = [
        n,
        s,
        s,
        0,
        0,
        s,
        n,
        s,
        0,
        0,
        s,
        s,
        n,
        0,
        0,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(a, r);
    }, t.prototype.desaturate = function() {
      this.saturate(-1);
    }, t.prototype.negative = function(e) {
      var r = [
        -1,
        0,
        0,
        1,
        0,
        0,
        -1,
        0,
        1,
        0,
        0,
        0,
        -1,
        1,
        0,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(r, e);
    }, t.prototype.sepia = function(e) {
      var r = [
        0.393,
        0.7689999,
        0.18899999,
        0,
        0,
        0.349,
        0.6859999,
        0.16799999,
        0,
        0,
        0.272,
        0.5339999,
        0.13099999,
        0,
        0,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(r, e);
    }, t.prototype.technicolor = function(e) {
      var r = [
        1.9125277891456083,
        -0.8545344976951645,
        -0.09155508482755585,
        0,
        11.793603434377337,
        -0.3087833385928097,
        1.7658908555458428,
        -0.10601743074722245,
        0,
        -70.35205161461398,
        -0.231103377548616,
        -0.7501899197440212,
        1.847597816108189,
        0,
        30.950940869491138,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(r, e);
    }, t.prototype.polaroid = function(e) {
      var r = [
        1.438,
        -0.062,
        -0.062,
        0,
        0,
        -0.122,
        1.378,
        -0.122,
        0,
        0,
        -0.016,
        -0.016,
        1.483,
        0,
        0,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(r, e);
    }, t.prototype.toBGR = function(e) {
      var r = [
        0,
        0,
        1,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(r, e);
    }, t.prototype.kodachrome = function(e) {
      var r = [
        1.1285582396593525,
        -0.3967382283601348,
        -0.03992559172921793,
        0,
        63.72958762196502,
        -0.16404339962244616,
        1.0835251566291304,
        -0.05498805115633132,
        0,
        24.732407896706203,
        -0.16786010706155763,
        -0.5603416277695248,
        1.6014850761964943,
        0,
        35.62982807460946,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(r, e);
    }, t.prototype.browni = function(e) {
      var r = [
        0.5997023498159715,
        0.34553243048391263,
        -0.2708298674538042,
        0,
        47.43192855600873,
        -0.037703249837783157,
        0.8609577587992641,
        0.15059552388459913,
        0,
        -36.96841498319127,
        0.24113635128153335,
        -0.07441037908422492,
        0.44972182064877153,
        0,
        -7.562075277591283,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(r, e);
    }, t.prototype.vintage = function(e) {
      var r = [
        0.6279345635605994,
        0.3202183420819367,
        -0.03965408211312453,
        0,
        9.651285835294123,
        0.02578397704808868,
        0.6441188644374771,
        0.03259127616149294,
        0,
        7.462829176470591,
        0.0466055556782719,
        -0.0851232987247891,
        0.5241648018700465,
        0,
        5.159190588235296,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(r, e);
    }, t.prototype.colorTone = function(e, r, n, s, a) {
      e = e || 0.2, r = r || 0.15, n = n || 16770432, s = s || 3375104;
      var o = (n >> 16 & 255) / 255, h = (n >> 8 & 255) / 255, l = (n & 255) / 255, u = (s >> 16 & 255) / 255, c = (s >> 8 & 255) / 255, f = (s & 255) / 255, p = [
        0.3,
        0.59,
        0.11,
        0,
        0,
        o,
        h,
        l,
        e,
        0,
        u,
        c,
        f,
        r,
        0,
        o - u,
        h - c,
        l - f,
        0,
        0
      ];
      this._loadMatrix(p, a);
    }, t.prototype.night = function(e, r) {
      e = e || 0.1;
      var n = [
        e * -2,
        -e,
        0,
        0,
        0,
        -e,
        0,
        e,
        0,
        0,
        0,
        e,
        e * 2,
        0,
        0,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(n, r);
    }, t.prototype.predator = function(e, r) {
      var n = [
        // row 1
        11.224130630493164 * e,
        -4.794486999511719 * e,
        -2.8746118545532227 * e,
        0 * e,
        0.40342438220977783 * e,
        // row 2
        -3.6330697536468506 * e,
        9.193157196044922 * e,
        -2.951810836791992 * e,
        0 * e,
        -1.316135048866272 * e,
        // row 3
        -3.2184197902679443 * e,
        -4.2375030517578125 * e,
        7.476448059082031 * e,
        0 * e,
        0.8044459223747253 * e,
        // row 4
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(n, r);
    }, t.prototype.lsd = function(e) {
      var r = [
        2,
        -0.4,
        0.5,
        0,
        0,
        -0.5,
        2,
        -0.4,
        0,
        0,
        -0.4,
        -0.5,
        3,
        0,
        0,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(r, e);
    }, t.prototype.reset = function() {
      var e = [
        1,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        1,
        0
      ];
      this._loadMatrix(e, !1);
    }, Object.defineProperty(t.prototype, "matrix", {
      /**
       * The matrix of the color matrix filter
       * @member {number[]}
       * @default [1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0]
       */
      get: function() {
        return this.uniforms.m;
      },
      set: function(e) {
        this.uniforms.m = e;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(t.prototype, "alpha", {
      /**
       * The opacity value to use when mixing the original and resultant colors.
       *
       * When the value is 0, the original color is used without modification.
       * When the value is 1, the result color is used.
       * When in the range (0, 1) the color is interpolated between the original and result by this amount.
       * @default 1
       */
      get: function() {
        return this.uniforms.uAlpha;
      },
      set: function(e) {
        this.uniforms.uAlpha = e;
      },
      enumerable: !1,
      configurable: !0
    }), t;
  })(nr)
);
Hl.prototype.grayscale = Hl.prototype.greyscale;
/*!
 * @pixi/filter-displacement - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/filter-displacement is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var $a = function(i, t) {
  return $a = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, $a(i, t);
};
function Ky(i, t) {
  $a(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var Jy = `varying vec2 vFilterCoord;
varying vec2 vTextureCoord;

uniform vec2 scale;
uniform mat2 rotation;
uniform sampler2D uSampler;
uniform sampler2D mapSampler;

uniform highp vec4 inputSize;
uniform vec4 inputClamp;

void main(void)
{
  vec4 map =  texture2D(mapSampler, vFilterCoord);

  map -= 0.5;
  map.xy = scale * inputSize.zw * (rotation * map.xy);

  gl_FragColor = texture2D(uSampler, clamp(vec2(vTextureCoord.x + map.x, vTextureCoord.y + map.y), inputClamp.xy, inputClamp.zw));
}
`, Qy = `attribute vec2 aVertexPosition;

uniform mat3 projectionMatrix;
uniform mat3 filterMatrix;

varying vec2 vTextureCoord;
varying vec2 vFilterCoord;

uniform vec4 inputSize;
uniform vec4 outputFrame;

vec4 filterVertexPosition( void )
{
    vec2 position = aVertexPosition * max(outputFrame.zw, vec2(0.)) + outputFrame.xy;

    return vec4((projectionMatrix * vec3(position, 1.0)).xy, 0.0, 1.0);
}

vec2 filterTextureCoord( void )
{
    return aVertexPosition * (outputFrame.zw * inputSize.zw);
}

void main(void)
{
	gl_Position = filterVertexPosition();
	vTextureCoord = filterTextureCoord();
	vFilterCoord = ( filterMatrix * vec3( vTextureCoord, 1.0)  ).xy;
}
`;
(function(i) {
  Ky(t, i);
  function t(e, r) {
    var n = this, s = new At();
    return e.renderable = !1, n = i.call(this, Qy, Jy, {
      mapSampler: e._texture,
      filterMatrix: s,
      scale: { x: 1, y: 1 },
      rotation: new Float32Array([1, 0, 0, 1])
    }) || this, n.maskSprite = e, n.maskMatrix = s, r == null && (r = 20), n.scale = new bt(r, r), n;
  }
  return t.prototype.apply = function(e, r, n, s) {
    this.uniforms.filterMatrix = e.calculateSpriteMatrix(this.maskMatrix, this.maskSprite), this.uniforms.scale.x = this.scale.x, this.uniforms.scale.y = this.scale.y;
    var a = this.maskSprite.worldTransform, o = Math.sqrt(a.a * a.a + a.b * a.b), h = Math.sqrt(a.c * a.c + a.d * a.d);
    o !== 0 && h !== 0 && (this.uniforms.rotation[0] = a.a / o, this.uniforms.rotation[1] = a.b / o, this.uniforms.rotation[2] = a.c / h, this.uniforms.rotation[3] = a.d / h), e.applyFilter(this, r, n, s);
  }, Object.defineProperty(t.prototype, "map", {
    /** The texture used for the displacement map. Must be power of 2 sized texture. */
    get: function() {
      return this.uniforms.mapSampler;
    },
    set: function(e) {
      this.uniforms.mapSampler = e;
    },
    enumerable: !1,
    configurable: !0
  }), t;
})(nr);
/*!
 * @pixi/filter-fxaa - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/filter-fxaa is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Za = function(i, t) {
  return Za = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Za(i, t);
};
function t0(i, t) {
  Za(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var e0 = `
attribute vec2 aVertexPosition;

uniform mat3 projectionMatrix;

varying vec2 v_rgbNW;
varying vec2 v_rgbNE;
varying vec2 v_rgbSW;
varying vec2 v_rgbSE;
varying vec2 v_rgbM;

varying vec2 vFragCoord;

uniform vec4 inputSize;
uniform vec4 outputFrame;

vec4 filterVertexPosition( void )
{
    vec2 position = aVertexPosition * max(outputFrame.zw, vec2(0.)) + outputFrame.xy;

    return vec4((projectionMatrix * vec3(position, 1.0)).xy, 0.0, 1.0);
}

void texcoords(vec2 fragCoord, vec2 inverseVP,
               out vec2 v_rgbNW, out vec2 v_rgbNE,
               out vec2 v_rgbSW, out vec2 v_rgbSE,
               out vec2 v_rgbM) {
    v_rgbNW = (fragCoord + vec2(-1.0, -1.0)) * inverseVP;
    v_rgbNE = (fragCoord + vec2(1.0, -1.0)) * inverseVP;
    v_rgbSW = (fragCoord + vec2(-1.0, 1.0)) * inverseVP;
    v_rgbSE = (fragCoord + vec2(1.0, 1.0)) * inverseVP;
    v_rgbM = vec2(fragCoord * inverseVP);
}

void main(void) {

   gl_Position = filterVertexPosition();

   vFragCoord = aVertexPosition * outputFrame.zw;

   texcoords(vFragCoord, inputSize.zw, v_rgbNW, v_rgbNE, v_rgbSW, v_rgbSE, v_rgbM);
}
`, r0 = `varying vec2 v_rgbNW;
varying vec2 v_rgbNE;
varying vec2 v_rgbSW;
varying vec2 v_rgbSE;
varying vec2 v_rgbM;

varying vec2 vFragCoord;
uniform sampler2D uSampler;
uniform highp vec4 inputSize;


/**
 Basic FXAA implementation based on the code on geeks3d.com with the
 modification that the texture2DLod stuff was removed since it's
 unsupported by WebGL.

 --

 From:
 https://github.com/mitsuhiko/webgl-meincraft

 Copyright (c) 2011 by Armin Ronacher.

 Some rights reserved.

 Redistribution and use in source and binary forms, with or without
 modification, are permitted provided that the following conditions are
 met:

 * Redistributions of source code must retain the above copyright
 notice, this list of conditions and the following disclaimer.

 * Redistributions in binary form must reproduce the above
 copyright notice, this list of conditions and the following
 disclaimer in the documentation and/or other materials provided
 with the distribution.

 * The names of the contributors may not be used to endorse or
 promote products derived from this software without specific
 prior written permission.

 THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
 "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
 LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
 A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
 OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
 SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
 LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
 DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
 THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
 (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
 OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 */

#ifndef FXAA_REDUCE_MIN
#define FXAA_REDUCE_MIN   (1.0/ 128.0)
#endif
#ifndef FXAA_REDUCE_MUL
#define FXAA_REDUCE_MUL   (1.0 / 8.0)
#endif
#ifndef FXAA_SPAN_MAX
#define FXAA_SPAN_MAX     8.0
#endif

//optimized version for mobile, where dependent
//texture reads can be a bottleneck
vec4 fxaa(sampler2D tex, vec2 fragCoord, vec2 inverseVP,
          vec2 v_rgbNW, vec2 v_rgbNE,
          vec2 v_rgbSW, vec2 v_rgbSE,
          vec2 v_rgbM) {
    vec4 color;
    vec3 rgbNW = texture2D(tex, v_rgbNW).xyz;
    vec3 rgbNE = texture2D(tex, v_rgbNE).xyz;
    vec3 rgbSW = texture2D(tex, v_rgbSW).xyz;
    vec3 rgbSE = texture2D(tex, v_rgbSE).xyz;
    vec4 texColor = texture2D(tex, v_rgbM);
    vec3 rgbM  = texColor.xyz;
    vec3 luma = vec3(0.299, 0.587, 0.114);
    float lumaNW = dot(rgbNW, luma);
    float lumaNE = dot(rgbNE, luma);
    float lumaSW = dot(rgbSW, luma);
    float lumaSE = dot(rgbSE, luma);
    float lumaM  = dot(rgbM,  luma);
    float lumaMin = min(lumaM, min(min(lumaNW, lumaNE), min(lumaSW, lumaSE)));
    float lumaMax = max(lumaM, max(max(lumaNW, lumaNE), max(lumaSW, lumaSE)));

    mediump vec2 dir;
    dir.x = -((lumaNW + lumaNE) - (lumaSW + lumaSE));
    dir.y =  ((lumaNW + lumaSW) - (lumaNE + lumaSE));

    float dirReduce = max((lumaNW + lumaNE + lumaSW + lumaSE) *
                          (0.25 * FXAA_REDUCE_MUL), FXAA_REDUCE_MIN);

    float rcpDirMin = 1.0 / (min(abs(dir.x), abs(dir.y)) + dirReduce);
    dir = min(vec2(FXAA_SPAN_MAX, FXAA_SPAN_MAX),
              max(vec2(-FXAA_SPAN_MAX, -FXAA_SPAN_MAX),
                  dir * rcpDirMin)) * inverseVP;

    vec3 rgbA = 0.5 * (
                       texture2D(tex, fragCoord * inverseVP + dir * (1.0 / 3.0 - 0.5)).xyz +
                       texture2D(tex, fragCoord * inverseVP + dir * (2.0 / 3.0 - 0.5)).xyz);
    vec3 rgbB = rgbA * 0.5 + 0.25 * (
                                     texture2D(tex, fragCoord * inverseVP + dir * -0.5).xyz +
                                     texture2D(tex, fragCoord * inverseVP + dir * 0.5).xyz);

    float lumaB = dot(rgbB, luma);
    if ((lumaB < lumaMin) || (lumaB > lumaMax))
        color = vec4(rgbA, texColor.a);
    else
        color = vec4(rgbB, texColor.a);
    return color;
}

void main() {

      vec4 color;

      color = fxaa(uSampler, vFragCoord, inputSize.zw, v_rgbNW, v_rgbNE, v_rgbSW, v_rgbSE, v_rgbM);

      gl_FragColor = color;
}
`;
(function(i) {
  t0(t, i);
  function t() {
    return i.call(this, e0, r0) || this;
  }
  return t;
})(nr);
/*!
 * @pixi/filter-noise - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/filter-noise is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Ka = function(i, t) {
  return Ka = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Ka(i, t);
};
function i0(i, t) {
  Ka(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var n0 = `precision highp float;

varying vec2 vTextureCoord;
varying vec4 vColor;

uniform float uNoise;
uniform float uSeed;
uniform sampler2D uSampler;

float rand(vec2 co)
{
    return fract(sin(dot(co.xy, vec2(12.9898, 78.233))) * 43758.5453);
}

void main()
{
    vec4 color = texture2D(uSampler, vTextureCoord);
    float randomValue = rand(gl_FragCoord.xy * uSeed);
    float diff = (randomValue - 0.5) * uNoise;

    // Un-premultiply alpha before applying the color matrix. See issue #3539.
    if (color.a > 0.0) {
        color.rgb /= color.a;
    }

    color.r += diff;
    color.g += diff;
    color.b += diff;

    // Premultiply alpha again.
    color.rgb *= color.a;

    gl_FragColor = color;
}
`;
(function(i) {
  i0(t, i);
  function t(e, r) {
    e === void 0 && (e = 0.5), r === void 0 && (r = Math.random());
    var n = i.call(this, Yu, n0, {
      uNoise: 0,
      uSeed: 0
    }) || this;
    return n.noise = e, n.seed = r, n;
  }
  return Object.defineProperty(t.prototype, "noise", {
    /**
     * The amount of noise to apply, this value should be in the range (0, 1].
     * @default 0.5
     */
    get: function() {
      return this.uniforms.uNoise;
    },
    set: function(e) {
      this.uniforms.uNoise = e;
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "seed", {
    /** A seed value to apply to the random noise generation. `Math.random()` is a good value to use. */
    get: function() {
      return this.uniforms.uSeed;
    },
    set: function(e) {
      this.uniforms.uSeed = e;
    },
    enumerable: !1,
    configurable: !0
  }), t;
})(nr);
/*!
 * @pixi/mixin-cache-as-bitmap - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/mixin-cache-as-bitmap is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
var oc = new At();
Dt.prototype._cacheAsBitmap = !1;
Dt.prototype._cacheData = null;
Dt.prototype._cacheAsBitmapResolution = null;
Dt.prototype._cacheAsBitmapMultisample = St.NONE;
var s0 = (
  /** @class */
  /* @__PURE__ */ (function() {
    function i() {
      this.textureCacheId = null, this.originalRender = null, this.originalRenderCanvas = null, this.originalCalculateBounds = null, this.originalGetLocalBounds = null, this.originalUpdateTransform = null, this.originalDestroy = null, this.originalMask = null, this.originalFilterArea = null, this.originalContainsPoint = null, this.sprite = null;
    }
    return i;
  })()
);
Object.defineProperties(Dt.prototype, {
  /**
   * The resolution to use for cacheAsBitmap. By default this will use the renderer's resolution
   * but can be overriden for performance. Lower values will reduce memory usage at the expense
   * of render quality. A falsey value of `null` or `0` will default to the renderer's resolution.
   * If `cacheAsBitmap` is set to `true`, this will re-render with the new resolution.
   * @member {number} cacheAsBitmapResolution
   * @memberof PIXI.DisplayObject#
   * @default null
   */
  cacheAsBitmapResolution: {
    get: function() {
      return this._cacheAsBitmapResolution;
    },
    set: function(i) {
      i !== this._cacheAsBitmapResolution && (this._cacheAsBitmapResolution = i, this.cacheAsBitmap && (this.cacheAsBitmap = !1, this.cacheAsBitmap = !0));
    }
  },
  /**
   * The number of samples to use for cacheAsBitmap. If set to `null`, the renderer's
   * sample count is used.
   * If `cacheAsBitmap` is set to `true`, this will re-render with the new number of samples.
   * @member {number} cacheAsBitmapMultisample
   * @memberof PIXI.DisplayObject#
   * @default PIXI.MSAA_QUALITY.NONE
   */
  cacheAsBitmapMultisample: {
    get: function() {
      return this._cacheAsBitmapMultisample;
    },
    set: function(i) {
      i !== this._cacheAsBitmapMultisample && (this._cacheAsBitmapMultisample = i, this.cacheAsBitmap && (this.cacheAsBitmap = !1, this.cacheAsBitmap = !0));
    }
  },
  /**
   * Set this to true if you want this display object to be cached as a bitmap.
   * This basically takes a snap shot of the display object as it is at that moment. It can
   * provide a performance benefit for complex static displayObjects.
   * To remove simply set this property to `false`
   *
   * IMPORTANT GOTCHA - Make sure that all your textures are preloaded BEFORE setting this property to true
   * as it will take a snapshot of what is currently there. If the textures have not loaded then they will not appear.
   * @member {boolean}
   * @memberof PIXI.DisplayObject#
   */
  cacheAsBitmap: {
    get: function() {
      return this._cacheAsBitmap;
    },
    set: function(i) {
      if (this._cacheAsBitmap !== i) {
        this._cacheAsBitmap = i;
        var t;
        i ? (this._cacheData || (this._cacheData = new s0()), t = this._cacheData, t.originalRender = this.render, t.originalRenderCanvas = this.renderCanvas, t.originalUpdateTransform = this.updateTransform, t.originalCalculateBounds = this.calculateBounds, t.originalGetLocalBounds = this.getLocalBounds, t.originalDestroy = this.destroy, t.originalContainsPoint = this.containsPoint, t.originalMask = this._mask, t.originalFilterArea = this.filterArea, this.render = this._renderCached, this.renderCanvas = this._renderCachedCanvas, this.destroy = this._cacheAsBitmapDestroy) : (t = this._cacheData, t.sprite && this._destroyCachedDisplayObject(), this.render = t.originalRender, this.renderCanvas = t.originalRenderCanvas, this.calculateBounds = t.originalCalculateBounds, this.getLocalBounds = t.originalGetLocalBounds, this.destroy = t.originalDestroy, this.updateTransform = t.originalUpdateTransform, this.containsPoint = t.originalContainsPoint, this._mask = t.originalMask, this.filterArea = t.originalFilterArea);
      }
    }
  }
});
Dt.prototype._renderCached = function(t) {
  !this.visible || this.worldAlpha <= 0 || !this.renderable || (this._initCachedDisplayObject(t), this._cacheData.sprite.transform._worldID = this.transform._worldID, this._cacheData.sprite.worldAlpha = this.worldAlpha, this._cacheData.sprite._render(t));
};
Dt.prototype._initCachedDisplayObject = function(t) {
  var e;
  if (!(this._cacheData && this._cacheData.sprite)) {
    var r = this.alpha;
    this.alpha = 1, t.batch.flush();
    var n = this.getLocalBounds(null, !0).clone();
    if (this.filters && this.filters.length) {
      var s = this.filters[0].padding;
      n.pad(s);
    }
    n.ceil(it.RESOLUTION);
    var a = t.renderTexture.current, o = t.renderTexture.sourceFrame.clone(), h = t.renderTexture.destinationFrame.clone(), l = t.projection.transform, u = Pr.create({
      width: n.width,
      height: n.height,
      resolution: this.cacheAsBitmapResolution || t.resolution,
      multisample: (e = this.cacheAsBitmapMultisample) !== null && e !== void 0 ? e : t.multisample
    }), c = "cacheAsBitmap_" + wr();
    this._cacheData.textureCacheId = c, pt.addToCache(u.baseTexture, c), lt.addToCache(u, c);
    var f = this.transform.localTransform.copyTo(oc).invert().translate(-n.x, -n.y);
    this.render = this._cacheData.originalRender, t.render(this, { renderTexture: u, clear: !0, transform: f, skipUpdateTransform: !1 }), t.framebuffer.blit(), t.projection.transform = l, t.renderTexture.bind(a, o, h), this.render = this._renderCached, this.updateTransform = this.displayObjectUpdateTransform, this.calculateBounds = this._calculateCachedBounds, this.getLocalBounds = this._getCachedLocalBounds, this._mask = null, this.filterArea = null, this.alpha = r;
    var p = new Mi(u);
    p.transform.worldTransform = this.transform.worldTransform, p.anchor.x = -(n.x / n.width), p.anchor.y = -(n.y / n.height), p.alpha = r, p._bounds = this._bounds, this._cacheData.sprite = p, this.transform._parentID = -1, this.parent ? this.updateTransform() : (this.enableTempParent(), this.updateTransform(), this.disableTempParent(null)), this.containsPoint = p.containsPoint.bind(p);
  }
};
Dt.prototype._renderCachedCanvas = function(t) {
  !this.visible || this.worldAlpha <= 0 || !this.renderable || (this._initCachedDisplayObjectCanvas(t), this._cacheData.sprite.worldAlpha = this.worldAlpha, this._cacheData.sprite._renderCanvas(t));
};
Dt.prototype._initCachedDisplayObjectCanvas = function(t) {
  if (!(this._cacheData && this._cacheData.sprite)) {
    var e = this.getLocalBounds(null, !0), r = this.alpha;
    this.alpha = 1;
    var n = t.context, s = t._projTransform;
    e.ceil(it.RESOLUTION);
    var a = Pr.create({ width: e.width, height: e.height }), o = "cacheAsBitmap_" + wr();
    this._cacheData.textureCacheId = o, pt.addToCache(a.baseTexture, o), lt.addToCache(a, o);
    var h = oc;
    this.transform.localTransform.copyTo(h), h.invert(), h.tx -= e.x, h.ty -= e.y, this.renderCanvas = this._cacheData.originalRenderCanvas, t.render(this, { renderTexture: a, clear: !0, transform: h, skipUpdateTransform: !1 }), t.context = n, t._projTransform = s, this.renderCanvas = this._renderCachedCanvas, this.updateTransform = this.displayObjectUpdateTransform, this.calculateBounds = this._calculateCachedBounds, this.getLocalBounds = this._getCachedLocalBounds, this._mask = null, this.filterArea = null, this.alpha = r;
    var l = new Mi(a);
    l.transform.worldTransform = this.transform.worldTransform, l.anchor.x = -(e.x / e.width), l.anchor.y = -(e.y / e.height), l.alpha = r, l._bounds = this._bounds, this._cacheData.sprite = l, this.transform._parentID = -1, this.parent ? this.updateTransform() : (this.parent = t._tempDisplayObjectParent, this.updateTransform(), this.parent = null), this.containsPoint = l.containsPoint.bind(l);
  }
};
Dt.prototype._calculateCachedBounds = function() {
  this._bounds.clear(), this._cacheData.sprite.transform._worldID = this.transform._worldID, this._cacheData.sprite._calculateBounds(), this._bounds.updateID = this._boundsID;
};
Dt.prototype._getCachedLocalBounds = function() {
  return this._cacheData.sprite.getLocalBounds(null);
};
Dt.prototype._destroyCachedDisplayObject = function() {
  this._cacheData.sprite._texture.destroy(!0), this._cacheData.sprite = null, pt.removeFromCache(this._cacheData.textureCacheId), lt.removeFromCache(this._cacheData.textureCacheId), this._cacheData.textureCacheId = null;
};
Dt.prototype._cacheAsBitmapDestroy = function(t) {
  this.cacheAsBitmap = !1, this.destroy(t);
};
/*!
 * @pixi/mixin-get-child-by-name - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/mixin-get-child-by-name is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
Dt.prototype.name = null;
_e.prototype.getChildByName = function(t, e) {
  for (var r = 0, n = this.children.length; r < n; r++)
    if (this.children[r].name === t)
      return this.children[r];
  if (e)
    for (var r = 0, n = this.children.length; r < n; r++) {
      var s = this.children[r];
      if (s.getChildByName) {
        var a = s.getChildByName(t, !0);
        if (a)
          return a;
      }
    }
  return null;
};
/*!
 * @pixi/mixin-get-global-position - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/mixin-get-global-position is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
Dt.prototype.getGlobalPosition = function(t, e) {
  return t === void 0 && (t = new bt()), e === void 0 && (e = !1), this.parent ? this.parent.toGlobal(this.position, t, e) : (t.x = this.position.x, t.y = this.position.y), t;
};
/*!
 * @pixi/app - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/app is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
var a0 = (
  /** @class */
  (function() {
    function i() {
    }
    return i.init = function(t) {
      var e = this;
      Object.defineProperty(
        this,
        "resizeTo",
        /**
         * The HTML element or window to automatically resize the
         * renderer's view element to match width and height.
         * @member {Window|HTMLElement}
         * @name resizeTo
         * @memberof PIXI.Application#
         */
        {
          set: function(r) {
            globalThis.removeEventListener("resize", this.queueResize), this._resizeTo = r, r && (globalThis.addEventListener("resize", this.queueResize), this.resize());
          },
          get: function() {
            return this._resizeTo;
          }
        }
      ), this.queueResize = function() {
        e._resizeTo && (e.cancelResize(), e._resizeId = requestAnimationFrame(function() {
          return e.resize();
        }));
      }, this.cancelResize = function() {
        e._resizeId && (cancelAnimationFrame(e._resizeId), e._resizeId = null);
      }, this.resize = function() {
        if (e._resizeTo) {
          e.cancelResize();
          var r, n;
          if (e._resizeTo === globalThis.window)
            r = globalThis.innerWidth, n = globalThis.innerHeight;
          else {
            var s = e._resizeTo, a = s.clientWidth, o = s.clientHeight;
            r = a, n = o;
          }
          e.renderer.resize(r, n);
        }
      }, this._resizeId = null, this._resizeTo = null, this.resizeTo = t.resizeTo || null;
    }, i.destroy = function() {
      globalThis.removeEventListener("resize", this.queueResize), this.cancelResize(), this.cancelResize = null, this.queueResize = null, this.resizeTo = null, this.resize = null;
    }, i.extension = _t.Application, i;
  })()
), hc = (
  /** @class */
  (function() {
    function i(t) {
      var e = this;
      this.stage = new _e(), t = Object.assign({
        forceCanvas: !1
      }, t), this.renderer = Dg(t), i._plugins.forEach(function(r) {
        r.init.call(e, t);
      });
    }
    return i.registerPlugin = function(t) {
      me("6.5.0", "Application.registerPlugin() is deprecated, use extensions.add()"), Ye.add({
        type: _t.Application,
        ref: t
      });
    }, i.prototype.render = function() {
      this.renderer.render(this.stage);
    }, Object.defineProperty(i.prototype, "view", {
      /**
       * Reference to the renderer's canvas element.
       * @member {HTMLCanvasElement}
       * @readonly
       */
      get: function() {
        return this.renderer.view;
      },
      enumerable: !1,
      configurable: !0
    }), Object.defineProperty(i.prototype, "screen", {
      /**
       * Reference to the renderer's screen rectangle. Its safe to use as `filterArea` or `hitArea` for the whole screen.
       * @member {PIXI.Rectangle}
       * @readonly
       */
      get: function() {
        return this.renderer.screen;
      },
      enumerable: !1,
      configurable: !0
    }), i.prototype.destroy = function(t, e) {
      var r = this, n = i._plugins.slice(0);
      n.reverse(), n.forEach(function(s) {
        s.destroy.call(r);
      }), this.stage.destroy(e), this.stage = null, this.renderer.destroy(t), this.renderer = null;
    }, i._plugins = [], i;
  })()
);
Ye.handleByList(_t.Application, hc._plugins);
Ye.add(a0);
/*!
 * @pixi/mesh-extras - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/mesh-extras is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Ja = function(i, t) {
  return Ja = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Ja(i, t);
};
function $r(i, t) {
  Ja(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
var o0 = (
  /** @class */
  (function(i) {
    $r(t, i);
    function t(e, r, n, s) {
      e === void 0 && (e = 100), r === void 0 && (r = 100), n === void 0 && (n = 10), s === void 0 && (s = 10);
      var a = i.call(this) || this;
      return a.segWidth = n, a.segHeight = s, a.width = e, a.height = r, a.build(), a;
    }
    return t.prototype.build = function() {
      for (var e = this.segWidth * this.segHeight, r = [], n = [], s = [], a = this.segWidth - 1, o = this.segHeight - 1, h = this.width / a, l = this.height / o, u = 0; u < e; u++) {
        var c = u % this.segWidth, f = u / this.segWidth | 0;
        r.push(c * h, f * l), n.push(c / a, f / o);
      }
      for (var p = a * o, u = 0; u < p; u++) {
        var v = u % a, m = u / a | 0, d = m * this.segWidth + v, x = m * this.segWidth + v + 1, S = (m + 1) * this.segWidth + v, C = (m + 1) * this.segWidth + v + 1;
        s.push(d, x, S, x, C, S);
      }
      this.buffers[0].data = new Float32Array(r), this.buffers[1].data = new Float32Array(n), this.indexBuffer.data = new Uint16Array(s), this.buffers[0].update(), this.buffers[1].update(), this.indexBuffer.update();
    }, t;
  })(Dn)
), h0 = (
  /** @class */
  (function(i) {
    $r(t, i);
    function t(e, r, n) {
      e === void 0 && (e = 200), n === void 0 && (n = 0);
      var s = i.call(this, new Float32Array(r.length * 4), new Float32Array(r.length * 4), new Uint16Array((r.length - 1) * 6)) || this;
      return s.points = r, s._width = e, s.textureScale = n, s.build(), s;
    }
    return Object.defineProperty(t.prototype, "width", {
      /**
       * The width (i.e., thickness) of the rope.
       * @readonly
       */
      get: function() {
        return this._width;
      },
      enumerable: !1,
      configurable: !0
    }), t.prototype.build = function() {
      var e = this.points;
      if (e) {
        var r = this.getBuffer("aVertexPosition"), n = this.getBuffer("aTextureCoord"), s = this.getIndex();
        if (!(e.length < 1)) {
          r.data.length / 4 !== e.length && (r.data = new Float32Array(e.length * 4), n.data = new Float32Array(e.length * 4), s.data = new Uint16Array((e.length - 1) * 6));
          var a = n.data, o = s.data;
          a[0] = 0, a[1] = 0, a[2] = 0, a[3] = 1;
          for (var h = 0, l = e[0], u = this._width * this.textureScale, c = e.length, f = 0; f < c; f++) {
            var p = f * 4;
            if (this.textureScale > 0) {
              var v = l.x - e[f].x, m = l.y - e[f].y, d = Math.sqrt(v * v + m * m);
              l = e[f], h += d / u;
            } else
              h = f / (c - 1);
            a[p] = h, a[p + 1] = 0, a[p + 2] = h, a[p + 3] = 1;
          }
          for (var x = 0, f = 0; f < c - 1; f++) {
            var p = f * 2;
            o[x++] = p, o[x++] = p + 1, o[x++] = p + 2, o[x++] = p + 2, o[x++] = p + 1, o[x++] = p + 3;
          }
          n.update(), s.update(), this.updateVertices();
        }
      }
    }, t.prototype.updateVertices = function() {
      var e = this.points;
      if (!(e.length < 1)) {
        for (var r = e[0], n, s = 0, a = 0, o = this.buffers[0].data, h = e.length, l = 0; l < h; l++) {
          var u = e[l], c = l * 4;
          l < e.length - 1 ? n = e[l + 1] : n = u, a = -(n.x - r.x), s = n.y - r.y;
          var f = Math.sqrt(s * s + a * a), p = this.textureScale > 0 ? this.textureScale * this._width / 2 : this._width / 2;
          s /= f, a /= f, s *= p, a *= p, o[c] = u.x + s, o[c + 1] = u.y + a, o[c + 2] = u.x - s, o[c + 3] = u.y - a, r = u;
        }
        this.buffers[0].update();
      }
    }, t.prototype.update = function() {
      this.textureScale > 0 ? this.build() : this.updateVertices();
    }, t;
  })(Dn)
);
(function(i) {
  $r(t, i);
  function t(e, r, n) {
    n === void 0 && (n = 0);
    var s = this, a = new h0(e.height, r, n), o = new bi(e);
    return n > 0 && (e.baseTexture.wrapMode = Ie.REPEAT), s = i.call(this, a, o) || this, s.autoUpdate = !0, s;
  }
  return t.prototype._render = function(e) {
    var r = this.geometry;
    (this.autoUpdate || r._width !== this.shader.texture.height) && (r._width = this.shader.texture.height, r.update()), i.prototype._render.call(this, e);
  }, t;
})(xi);
var l0 = (
  /** @class */
  (function(i) {
    $r(t, i);
    function t(e, r, n) {
      var s = this, a = new o0(e.width, e.height, r, n), o = new bi(lt.WHITE);
      return s = i.call(this, a, o) || this, s.texture = e, s.autoResize = !0, s;
    }
    return t.prototype.textureUpdated = function() {
      this._textureID = this.shader.texture._updateID;
      var e = this.geometry, r = this.shader.texture, n = r.width, s = r.height;
      this.autoResize && (e.width !== n || e.height !== s) && (e.width = this.shader.texture.width, e.height = this.shader.texture.height, e.build());
    }, Object.defineProperty(t.prototype, "texture", {
      get: function() {
        return this.shader.texture;
      },
      set: function(e) {
        this.shader.texture !== e && (this.shader.texture = e, this._textureID = -1, e.baseTexture.valid ? this.textureUpdated() : e.once("update", this.textureUpdated, this));
      },
      enumerable: !1,
      configurable: !0
    }), t.prototype._render = function(e) {
      this._textureID !== this.shader.texture._updateID && this.textureUpdated(), i.prototype._render.call(this, e);
    }, t.prototype.destroy = function(e) {
      this.shader.texture.off("update", this.textureUpdated, this), i.prototype.destroy.call(this, e);
    }, t;
  })(xi)
);
(function(i) {
  $r(t, i);
  function t(e, r, n, s, a) {
    e === void 0 && (e = lt.EMPTY);
    var o = this, h = new Dn(r, n, s);
    h.getBuffer("aVertexPosition").static = !1;
    var l = new bi(e);
    return o = i.call(this, h, l, null, a) || this, o.autoUpdate = !0, o;
  }
  return Object.defineProperty(t.prototype, "vertices", {
    /**
     * Collection of vertices data.
     * @type {Float32Array}
     */
    get: function() {
      return this.geometry.getBuffer("aVertexPosition").data;
    },
    set: function(e) {
      this.geometry.getBuffer("aVertexPosition").data = e;
    },
    enumerable: !1,
    configurable: !0
  }), t.prototype._render = function(e) {
    this.autoUpdate && this.geometry.getBuffer("aVertexPosition").update(), i.prototype._render.call(this, e);
  }, t;
})(xi);
var on = 10;
(function(i) {
  $r(t, i);
  function t(e, r, n, s, a) {
    r === void 0 && (r = on), n === void 0 && (n = on), s === void 0 && (s = on), a === void 0 && (a = on);
    var o = i.call(this, lt.WHITE, 4, 4) || this;
    return o._origWidth = e.orig.width, o._origHeight = e.orig.height, o._width = o._origWidth, o._height = o._origHeight, o._leftWidth = r, o._rightWidth = s, o._topHeight = n, o._bottomHeight = a, o.texture = e, o;
  }
  return t.prototype.textureUpdated = function() {
    this._textureID = this.shader.texture._updateID, this._refresh();
  }, Object.defineProperty(t.prototype, "vertices", {
    get: function() {
      return this.geometry.getBuffer("aVertexPosition").data;
    },
    set: function(e) {
      this.geometry.getBuffer("aVertexPosition").data = e;
    },
    enumerable: !1,
    configurable: !0
  }), t.prototype.updateHorizontalVertices = function() {
    var e = this.vertices, r = this._getMinScale();
    e[9] = e[11] = e[13] = e[15] = this._topHeight * r, e[17] = e[19] = e[21] = e[23] = this._height - this._bottomHeight * r, e[25] = e[27] = e[29] = e[31] = this._height;
  }, t.prototype.updateVerticalVertices = function() {
    var e = this.vertices, r = this._getMinScale();
    e[2] = e[10] = e[18] = e[26] = this._leftWidth * r, e[4] = e[12] = e[20] = e[28] = this._width - this._rightWidth * r, e[6] = e[14] = e[22] = e[30] = this._width;
  }, t.prototype._getMinScale = function() {
    var e = this._leftWidth + this._rightWidth, r = this._width > e ? 1 : this._width / e, n = this._topHeight + this._bottomHeight, s = this._height > n ? 1 : this._height / n, a = Math.min(r, s);
    return a;
  }, Object.defineProperty(t.prototype, "width", {
    /** The width of the NineSlicePlane, setting this will actually modify the vertices and UV's of this plane. */
    get: function() {
      return this._width;
    },
    set: function(e) {
      this._width = e, this._refresh();
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "height", {
    /** The height of the NineSlicePlane, setting this will actually modify the vertices and UV's of this plane. */
    get: function() {
      return this._height;
    },
    set: function(e) {
      this._height = e, this._refresh();
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "leftWidth", {
    /** The width of the left column. */
    get: function() {
      return this._leftWidth;
    },
    set: function(e) {
      this._leftWidth = e, this._refresh();
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "rightWidth", {
    /** The width of the right column. */
    get: function() {
      return this._rightWidth;
    },
    set: function(e) {
      this._rightWidth = e, this._refresh();
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "topHeight", {
    /** The height of the top row. */
    get: function() {
      return this._topHeight;
    },
    set: function(e) {
      this._topHeight = e, this._refresh();
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "bottomHeight", {
    /** The height of the bottom row. */
    get: function() {
      return this._bottomHeight;
    },
    set: function(e) {
      this._bottomHeight = e, this._refresh();
    },
    enumerable: !1,
    configurable: !0
  }), t.prototype._refresh = function() {
    var e = this.texture, r = this.geometry.buffers[1].data;
    this._origWidth = e.orig.width, this._origHeight = e.orig.height;
    var n = 1 / this._origWidth, s = 1 / this._origHeight;
    r[0] = r[8] = r[16] = r[24] = 0, r[1] = r[3] = r[5] = r[7] = 0, r[6] = r[14] = r[22] = r[30] = 1, r[25] = r[27] = r[29] = r[31] = 1, r[2] = r[10] = r[18] = r[26] = n * this._leftWidth, r[4] = r[12] = r[20] = r[28] = 1 - n * this._rightWidth, r[9] = r[11] = r[13] = r[15] = s * this._topHeight, r[17] = r[19] = r[21] = r[23] = 1 - s * this._bottomHeight, this.updateHorizontalVertices(), this.updateVerticalVertices(), this.geometry.buffers[0].update(), this.geometry.buffers[1].update();
  }, t;
})(l0);
/*!
 * @pixi/sprite-animated - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * @pixi/sprite-animated is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
/*! *****************************************************************************
Copyright (c) Microsoft Corporation.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
***************************************************************************** */
var Qa = function(i, t) {
  return Qa = Object.setPrototypeOf || { __proto__: [] } instanceof Array && function(e, r) {
    e.__proto__ = r;
  } || function(e, r) {
    for (var n in r)
      r.hasOwnProperty(n) && (e[n] = r[n]);
  }, Qa(i, t);
};
function u0(i, t) {
  Qa(i, t);
  function e() {
    this.constructor = i;
  }
  i.prototype = t === null ? Object.create(t) : (e.prototype = t.prototype, new e());
}
(function(i) {
  u0(t, i);
  function t(e, r) {
    r === void 0 && (r = !0);
    var n = i.call(this, e[0] instanceof lt ? e[0] : e[0].texture) || this;
    return n._textures = null, n._durations = null, n._autoUpdate = r, n._isConnectedToTicker = !1, n.animationSpeed = 1, n.loop = !0, n.updateAnchor = !1, n.onComplete = null, n.onFrameChange = null, n.onLoop = null, n._currentTime = 0, n._playing = !1, n._previousFrame = null, n.textures = e, n;
  }
  return t.prototype.stop = function() {
    this._playing && (this._playing = !1, this._autoUpdate && this._isConnectedToTicker && (Ut.shared.remove(this.update, this), this._isConnectedToTicker = !1));
  }, t.prototype.play = function() {
    this._playing || (this._playing = !0, this._autoUpdate && !this._isConnectedToTicker && (Ut.shared.add(this.update, this, ze.HIGH), this._isConnectedToTicker = !0));
  }, t.prototype.gotoAndStop = function(e) {
    this.stop();
    var r = this.currentFrame;
    this._currentTime = e, r !== this.currentFrame && this.updateTexture();
  }, t.prototype.gotoAndPlay = function(e) {
    var r = this.currentFrame;
    this._currentTime = e, r !== this.currentFrame && this.updateTexture(), this.play();
  }, t.prototype.update = function(e) {
    if (this._playing) {
      var r = this.animationSpeed * e, n = this.currentFrame;
      if (this._durations !== null) {
        var s = this._currentTime % 1 * this._durations[this.currentFrame];
        for (s += r / 60 * 1e3; s < 0; )
          this._currentTime--, s += this._durations[this.currentFrame];
        var a = Math.sign(this.animationSpeed * e);
        for (this._currentTime = Math.floor(this._currentTime); s >= this._durations[this.currentFrame]; )
          s -= this._durations[this.currentFrame] * a, this._currentTime += a;
        this._currentTime += s / this._durations[this.currentFrame];
      } else
        this._currentTime += r;
      this._currentTime < 0 && !this.loop ? (this.gotoAndStop(0), this.onComplete && this.onComplete()) : this._currentTime >= this._textures.length && !this.loop ? (this.gotoAndStop(this._textures.length - 1), this.onComplete && this.onComplete()) : n !== this.currentFrame && (this.loop && this.onLoop && (this.animationSpeed > 0 && this.currentFrame < n ? this.onLoop() : this.animationSpeed < 0 && this.currentFrame > n && this.onLoop()), this.updateTexture());
    }
  }, t.prototype.updateTexture = function() {
    var e = this.currentFrame;
    this._previousFrame !== e && (this._previousFrame = e, this._texture = this._textures[e], this._textureID = -1, this._textureTrimmedID = -1, this._cachedTint = 16777215, this.uvs = this._texture._uvs.uvsFloat32, this.updateAnchor && this._anchor.copyFrom(this._texture.defaultAnchor), this.onFrameChange && this.onFrameChange(this.currentFrame));
  }, t.prototype.destroy = function(e) {
    this.stop(), i.prototype.destroy.call(this, e), this.onComplete = null, this.onFrameChange = null, this.onLoop = null;
  }, t.fromFrames = function(e) {
    for (var r = [], n = 0; n < e.length; ++n)
      r.push(lt.from(e[n]));
    return new t(r);
  }, t.fromImages = function(e) {
    for (var r = [], n = 0; n < e.length; ++n)
      r.push(lt.from(e[n]));
    return new t(r);
  }, Object.defineProperty(t.prototype, "totalFrames", {
    /**
     * The total number of frames in the AnimatedSprite. This is the same as number of textures
     * assigned to the AnimatedSprite.
     * @readonly
     * @default 0
     */
    get: function() {
      return this._textures.length;
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "textures", {
    /** The array of textures used for this AnimatedSprite. */
    get: function() {
      return this._textures;
    },
    set: function(e) {
      if (e[0] instanceof lt)
        this._textures = e, this._durations = null;
      else {
        this._textures = [], this._durations = [];
        for (var r = 0; r < e.length; r++)
          this._textures.push(e[r].texture), this._durations.push(e[r].time);
      }
      this._previousFrame = null, this.gotoAndStop(0), this.updateTexture();
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "currentFrame", {
    /**
     * The AnimatedSprites current frame index.
     * @readonly
     */
    get: function() {
      var e = Math.floor(this._currentTime) % this._textures.length;
      return e < 0 && (e += this._textures.length), e;
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "playing", {
    /**
     * Indicates if the AnimatedSprite is currently playing.
     * @readonly
     */
    get: function() {
      return this._playing;
    },
    enumerable: !1,
    configurable: !0
  }), Object.defineProperty(t.prototype, "autoUpdate", {
    /** Whether to use PIXI.Ticker.shared to auto update animation time. */
    get: function() {
      return this._autoUpdate;
    },
    set: function(e) {
      e !== this._autoUpdate && (this._autoUpdate = e, !this._autoUpdate && this._isConnectedToTicker ? (Ut.shared.remove(this.update, this), this._isConnectedToTicker = !1) : this._autoUpdate && !this._isConnectedToTicker && this._playing && (Ut.shared.add(this.update, this), this._isConnectedToTicker = !0));
    },
    enumerable: !1,
    configurable: !0
  }), t;
})(Mi);
/*!
 * pixi.js - v6.5.10
 * Compiled Thu, 06 Jul 2023 15:25:11 UTC
 *
 * pixi.js is licensed under the MIT License.
 * http://www.opensource.org/licenses/mit-license
 */
Ye.add(
  // Install renderer plugins
  Wg,
  e_,
  Jg,
  W_,
  Ty,
  qu,
  Ay,
  // Install loader plugins
  Xy,
  __,
  H_,
  j_,
  Sy,
  // Install application plugins
  cm,
  l_
);
var cr = Math.pow, Mt = (i, t, e) => new Promise((r, n) => {
  var s = (h) => {
    try {
      o(e.next(h));
    } catch (l) {
      n(l);
    }
  }, a = (h) => {
    try {
      o(e.throw(h));
    } catch (l) {
      n(l);
    }
  }, o = (h) => h.done ? r(h.value) : Promise.resolve(h.value).then(s, a);
  o((e = e.apply(i, t)).next());
});
class go {
  constructor() {
    this._breathParameters = [], this._currentTime = 0;
  }
  static create() {
    return new go();
  }
  setParameters(t) {
    this._breathParameters = t;
  }
  getParameters() {
    return this._breathParameters;
  }
  updateParameters(t, e) {
    this._currentTime += e;
    const r = this._currentTime * 2 * 3.14159;
    for (let n = 0; n < this._breathParameters.length; ++n) {
      const s = this._breathParameters[n];
      t.addParameterValueById(s.parameterId, s.offset + s.peak * Math.sin(r / s.cycle), s.weight);
    }
  }
}
class ai {
  constructor(t, e, r, n, s) {
    this.parameterId = t ?? void 0, this.offset = e ?? 0, this.peak = r ?? 0, this.cycle = n ?? 0, this.weight = s ?? 0;
  }
}
const to = class {
  static create(i) {
    return new to(i);
  }
  setBlinkingInterval(i) {
    this._blinkingIntervalSeconds = i;
  }
  setBlinkingSetting(i, t, e) {
    this._closingSeconds = i, this._closedSeconds = t, this._openingSeconds = e;
  }
  setParameterIds(i) {
    this._parameterIds = i;
  }
  getParameterIds() {
    return this._parameterIds;
  }
  updateParameters(i, t) {
    this._userTimeSeconds += t;
    let e, r = 0;
    switch (this._blinkingState) {
      case ne.EyeState_Closing:
        r = (this._userTimeSeconds - this._stateStartTimeSeconds) / this._closingSeconds, r >= 1 && (r = 1, this._blinkingState = ne.EyeState_Closed, this._stateStartTimeSeconds = this._userTimeSeconds), e = 1 - r;
        break;
      case ne.EyeState_Closed:
        r = (this._userTimeSeconds - this._stateStartTimeSeconds) / this._closedSeconds, r >= 1 && (this._blinkingState = ne.EyeState_Opening, this._stateStartTimeSeconds = this._userTimeSeconds), e = 0;
        break;
      case ne.EyeState_Opening:
        r = (this._userTimeSeconds - this._stateStartTimeSeconds) / this._openingSeconds, r >= 1 && (r = 1, this._blinkingState = ne.EyeState_Interval, this._nextBlinkingTime = this.determinNextBlinkingTiming()), e = r;
        break;
      case ne.EyeState_Interval:
        this._nextBlinkingTime < this._userTimeSeconds && (this._blinkingState = ne.EyeState_Closing, this._stateStartTimeSeconds = this._userTimeSeconds), e = 1;
        break;
      case ne.EyeState_First:
      default:
        this._blinkingState = ne.EyeState_Interval, this._nextBlinkingTime = this.determinNextBlinkingTiming(), e = 1;
        break;
    }
    to.CloseIfZero || (e = -e);
    for (let n = 0; n < this._parameterIds.length; ++n)
      i.setParameterValueById(this._parameterIds[n], e);
  }
  constructor(i) {
    var t, e;
    this._blinkingState = ne.EyeState_First, this._nextBlinkingTime = 0, this._stateStartTimeSeconds = 0, this._blinkingIntervalSeconds = 4, this._closingSeconds = 0.1, this._closedSeconds = 0.05, this._openingSeconds = 0.15, this._userTimeSeconds = 0, this._parameterIds = [], i != null && (this._parameterIds = (e = (t = i.getEyeBlinkParameters()) == null ? void 0 : t.slice()) != null ? e : this._parameterIds);
  }
  determinNextBlinkingTiming() {
    const i = Math.random();
    return this._userTimeSeconds + i * (2 * this._blinkingIntervalSeconds - 1);
  }
};
let lc = to;
lc.CloseIfZero = !0;
var ne = /* @__PURE__ */ ((i) => (i[i.EyeState_First = 0] = "EyeState_First", i[i.EyeState_Interval = 1] = "EyeState_Interval", i[i.EyeState_Closing = 2] = "EyeState_Closing", i[i.EyeState_Closed = 3] = "EyeState_Closed", i[i.EyeState_Opening = 4] = "EyeState_Opening", i))(ne || {});
const c0 = 1e-3, jl = 0.5;
class _o {
  static create(t) {
    const e = new _o();
    typeof t.FadeInTime == "number" && (e._fadeTimeSeconds = t.FadeInTime, e._fadeTimeSeconds <= 0 && (e._fadeTimeSeconds = jl));
    const r = t.Groups, n = r.length;
    for (let s = 0; s < n; ++s) {
      const a = r[s], o = a.length;
      let h = 0;
      for (let l = 0; l < o; ++l) {
        const u = a[l], c = new An();
        c.partId = u.Id;
        const f = u.Link;
        if (f) {
          const p = f.length;
          for (let v = 0; v < p; ++v) {
            const m = new An();
            m.partId = f[v], c.link.push(m);
          }
        }
        e._partGroups.push(c), ++h;
      }
      e._partGroupCounts.push(h);
    }
    return e;
  }
  updateParameters(t, e) {
    t != this._lastModel && this.reset(t), this._lastModel = t, e < 0 && (e = 0);
    let r = 0;
    for (let n = 0; n < this._partGroupCounts.length; n++) {
      const s = this._partGroupCounts[n];
      this.doFade(t, e, r, s), r += s;
    }
    this.copyPartOpacities(t);
  }
  reset(t) {
    let e = 0;
    for (let r = 0; r < this._partGroupCounts.length; ++r) {
      const n = this._partGroupCounts[r];
      for (let s = e; s < e + n; ++s) {
        this._partGroups[s].initialize(t);
        const a = this._partGroups[s].partIndex, o = this._partGroups[s].parameterIndex;
        if (!(a < 0)) {
          t.setPartOpacityByIndex(a, s == e ? 1 : 0), t.setParameterValueByIndex(o, s == e ? 1 : 0);
          for (let h = 0; h < this._partGroups[s].link.length; ++h)
            this._partGroups[s].link[h].initialize(t);
        }
      }
      e += n;
    }
  }
  copyPartOpacities(t) {
    for (let e = 0; e < this._partGroups.length; ++e) {
      const r = this._partGroups[e];
      if (r.link.length == 0)
        continue;
      const n = this._partGroups[e].partIndex, s = t.getPartOpacityByIndex(n);
      for (let a = 0; a < r.link.length; ++a) {
        const h = r.link[a].partIndex;
        h < 0 || t.setPartOpacityByIndex(h, s);
      }
    }
  }
  doFade(t, e, r, n) {
    let s = -1, a = 1;
    const o = 0.5, h = 0.15;
    for (let l = r; l < r + n; ++l) {
      const u = this._partGroups[l].partIndex, c = this._partGroups[l].parameterIndex;
      if (t.getParameterValueByIndex(c) > c0) {
        if (s >= 0)
          break;
        s = l, a = t.getPartOpacityByIndex(u), a += e / this._fadeTimeSeconds, a > 1 && (a = 1);
      }
    }
    s < 0 && (s = 0, a = 1);
    for (let l = r; l < r + n; ++l) {
      const u = this._partGroups[l].partIndex;
      if (s == l)
        t.setPartOpacityByIndex(u, a);
      else {
        let c = t.getPartOpacityByIndex(u), f;
        a < o ? f = a * (o - 1) / o + 1 : f = (1 - a) * o / (1 - o), (1 - f) * (1 - a) > h && (f = 1 - h / (1 - a)), c > f && (c = f), t.setPartOpacityByIndex(u, c);
      }
    }
  }
  constructor() {
    this._fadeTimeSeconds = jl, this._lastModel = void 0, this._partGroups = [], this._partGroupCounts = [];
  }
}
class An {
  constructor(t) {
    this.parameterIndex = 0, this.partIndex = 0, this.partId = "", this.link = [], t != null && this.assignment(t);
  }
  assignment(t) {
    return this.partId = t.partId, this.link = t.link.map((e) => e.clone()), this;
  }
  initialize(t) {
    this.parameterIndex = t.getParameterIndex(this.partId), this.partIndex = t.getPartIndex(this.partId), t.setParameterValueByIndex(this.parameterIndex, 1);
  }
  clone() {
    const t = new An();
    return t.partId = this.partId, t.parameterIndex = this.parameterIndex, t.partIndex = this.partIndex, t.link = this.link.map((e) => e.clone()), t;
  }
}
class ut {
  constructor(t, e) {
    this.x = t || 0, this.y = e || 0;
  }
  add(t) {
    const e = new ut(0, 0);
    return e.x = this.x + t.x, e.y = this.y + t.y, e;
  }
  substract(t) {
    const e = new ut(0, 0);
    return e.x = this.x - t.x, e.y = this.y - t.y, e;
  }
  multiply(t) {
    const e = new ut(0, 0);
    return e.x = this.x * t.x, e.y = this.y * t.y, e;
  }
  multiplyByScaler(t) {
    return this.multiply(new ut(t, t));
  }
  division(t) {
    const e = new ut(0, 0);
    return e.x = this.x / t.x, e.y = this.y / t.y, e;
  }
  divisionByScalar(t) {
    return this.division(new ut(t, t));
  }
  getLength() {
    return Math.sqrt(this.x * this.x + this.y * this.y);
  }
  getDistanceWith(t) {
    return Math.sqrt((this.x - t.x) * (this.x - t.x) + (this.y - t.y) * (this.y - t.y));
  }
  dot(t) {
    return this.x * t.x + this.y * t.y;
  }
  normalize() {
    const t = Math.pow(this.x * this.x + this.y * this.y, 0.5);
    this.x = this.x / t, this.y = this.y / t;
  }
  isEqual(t) {
    return this.x == t.x && this.y == t.y;
  }
  isNotEqual(t) {
    return !this.isEqual(t);
  }
}
const dn = class {
  static range(i, t, e) {
    return i < t ? i = t : i > e && (i = e), i;
  }
  static sin(i) {
    return Math.sin(i);
  }
  static cos(i) {
    return Math.cos(i);
  }
  static abs(i) {
    return Math.abs(i);
  }
  static sqrt(i) {
    return Math.sqrt(i);
  }
  static cbrt(i) {
    if (i === 0)
      return i;
    let t = i;
    const e = t < 0;
    e && (t = -t);
    let r;
    return t === 1 / 0 ? r = 1 / 0 : (r = Math.exp(Math.log(t) / 3), r = (t / (r * r) + 2 * r) / 3), e ? -r : r;
  }
  static getEasingSine(i) {
    return i < 0 ? 0 : i > 1 ? 1 : 0.5 - 0.5 * this.cos(i * Math.PI);
  }
  static max(i, t) {
    return i > t ? i : t;
  }
  static min(i, t) {
    return i > t ? t : i;
  }
  static degreesToRadian(i) {
    return i / 180 * Math.PI;
  }
  static radianToDegrees(i) {
    return i * 180 / Math.PI;
  }
  static directionToRadian(i, t) {
    const e = Math.atan2(t.y, t.x), r = Math.atan2(i.y, i.x);
    let n = e - r;
    for (; n < -Math.PI; )
      n += Math.PI * 2;
    for (; n > Math.PI; )
      n -= Math.PI * 2;
    return n;
  }
  static directionToDegrees(i, t) {
    const e = this.directionToRadian(i, t);
    let r = this.radianToDegrees(e);
    return t.x - i.x > 0 && (r = -r), r;
  }
  static radianToDirection(i) {
    const t = new ut();
    return t.x = this.sin(i), t.y = this.cos(i), t;
  }
  static quadraticEquation(i, t, e) {
    return this.abs(i) < dn.Epsilon ? this.abs(t) < dn.Epsilon ? -e : -e / t : -(t + this.sqrt(t * t - 4 * i * e)) / (2 * i);
  }
  static cardanoAlgorithmForBezier(i, t, e, r) {
    if (this.sqrt(i) < dn.Epsilon)
      return this.range(this.quadraticEquation(t, e, r), 0, 1);
    const n = t / i, s = e / i, a = r / i, o = (3 * s - n * n) / 3, h = o / 3, l = (2 * n * n * n - 9 * n * s + 27 * a) / 27, u = l / 2, c = u * u + h * h * h, f = 0.5, p = f + 0.01;
    if (c < 0) {
      const S = -o / 3, C = S * S * S, D = this.sqrt(C), y = -l / (2 * D), b = this.range(y, -1, 1), g = Math.acos(b), R = 2 * this.cbrt(D), L = R * this.cos(g / 3) - n / 3;
      if (this.abs(L - f) < p)
        return this.range(L, 0, 1);
      const U = R * this.cos((g + 2 * Math.PI) / 3) - n / 3;
      if (this.abs(U - f) < p)
        return this.range(U, 0, 1);
      const N = R * this.cos((g + 4 * Math.PI) / 3) - n / 3;
      return this.range(N, 0, 1);
    }
    if (c == 0) {
      let S;
      u < 0 ? S = this.cbrt(-u) : S = -this.cbrt(u);
      const C = 2 * S - n / 3;
      if (this.abs(C - f) < p)
        return this.range(C, 0, 1);
      const D = -S - n / 3;
      return this.range(D, 0, 1);
    }
    const v = this.sqrt(c), m = this.cbrt(v - u), d = this.cbrt(v + u), x = m - d - n / 3;
    return this.range(x, 0, 1);
  }
  constructor() {
  }
};
let xt = dn;
xt.Epsilon = 1e-5;
class oe {
  constructor() {
    this._tr = new Float32Array(16), this.loadIdentity();
  }
  static multiply(t, e, r) {
    const n = new Float32Array([
      0,
      0,
      0,
      0,
      0,
      0,
      0,
      0,
      0,
      0,
      0,
      0,
      0,
      0,
      0,
      0
    ]), s = 4;
    for (let a = 0; a < s; ++a)
      for (let o = 0; o < s; ++o)
        for (let h = 0; h < s; ++h)
          n[o + a * 4] += t[h + a * 4] * e[o + h * 4];
    for (let a = 0; a < 16; ++a)
      r[a] = n[a];
  }
  loadIdentity() {
    const t = new Float32Array([
      1,
      0,
      0,
      0,
      0,
      1,
      0,
      0,
      0,
      0,
      1,
      0,
      0,
      0,
      0,
      1
    ]);
    this.setMatrix(t);
  }
  setMatrix(t) {
    for (let e = 0; e < 16; ++e)
      this._tr[e] = t[e];
  }
  getArray() {
    return this._tr;
  }
  getScaleX() {
    return this._tr[0];
  }
  getScaleY() {
    return this._tr[5];
  }
  getTranslateX() {
    return this._tr[12];
  }
  getTranslateY() {
    return this._tr[13];
  }
  transformX(t) {
    return this._tr[0] * t + this._tr[12];
  }
  transformY(t) {
    return this._tr[5] * t + this._tr[13];
  }
  invertTransformX(t) {
    return (t - this._tr[12]) / this._tr[0];
  }
  invertTransformY(t) {
    return (t - this._tr[13]) / this._tr[5];
  }
  translateRelative(t, e) {
    const r = new Float32Array([
      1,
      0,
      0,
      0,
      0,
      1,
      0,
      0,
      0,
      0,
      1,
      0,
      t,
      e,
      0,
      1
    ]);
    oe.multiply(r, this._tr, this._tr);
  }
  translate(t, e) {
    this._tr[12] = t, this._tr[13] = e;
  }
  translateX(t) {
    this._tr[12] = t;
  }
  translateY(t) {
    this._tr[13] = t;
  }
  scaleRelative(t, e) {
    const r = new Float32Array([
      t,
      0,
      0,
      0,
      0,
      e,
      0,
      0,
      0,
      0,
      1,
      0,
      0,
      0,
      0,
      1
    ]);
    oe.multiply(r, this._tr, this._tr);
  }
  scale(t, e) {
    this._tr[0] = t, this._tr[5] = e;
  }
  multiplyByMatrix(t) {
    oe.multiply(t.getArray(), this._tr, this._tr);
  }
  clone() {
    const t = new oe();
    for (let e = 0; e < this._tr.length; e++)
      t._tr[e] = this._tr[e];
    return t;
  }
}
class yo {
  initialize(t) {
    this._model = t;
  }
  drawModel() {
    this.getModel() != null && this.doDrawModel();
  }
  setMvpMatrix(t) {
    this._mvpMatrix4x4.setMatrix(t.getArray());
  }
  getMvpMatrix() {
    return this._mvpMatrix4x4;
  }
  setModelColor(t, e, r, n) {
    t < 0 ? t = 0 : t > 1 && (t = 1), e < 0 ? e = 0 : e > 1 && (e = 1), r < 0 ? r = 0 : r > 1 && (r = 1), n < 0 ? n = 0 : n > 1 && (n = 1), this._modelColor.R = t, this._modelColor.G = e, this._modelColor.B = r, this._modelColor.A = n;
  }
  getModelColor() {
    return Object.assign({}, this._modelColor);
  }
  setIsPremultipliedAlpha(t) {
    this._isPremultipliedAlpha = t;
  }
  isPremultipliedAlpha() {
    return this._isPremultipliedAlpha;
  }
  setIsCulling(t) {
    this._isCulling = t;
  }
  isCulling() {
    return this._isCulling;
  }
  setAnisotropy(t) {
    this._anisortopy = t;
  }
  getAnisotropy() {
    return this._anisortopy;
  }
  getModel() {
    return this._model;
  }
  constructor() {
    this._isCulling = !1, this._isPremultipliedAlpha = !1, this._anisortopy = 0, this._modelColor = new ui(), this._mvpMatrix4x4 = new oe(), this._mvpMatrix4x4.loadIdentity();
  }
}
var Qe = /* @__PURE__ */ ((i) => (i[i.CubismBlendMode_Normal = 0] = "CubismBlendMode_Normal", i[i.CubismBlendMode_Additive = 1] = "CubismBlendMode_Additive", i[i.CubismBlendMode_Multiplicative = 2] = "CubismBlendMode_Multiplicative", i))(Qe || {});
class ui {
  constructor() {
    this.R = 1, this.G = 1, this.B = 1, this.A = 1;
  }
}
let we = !1, Nr = !1, Ur;
const ga = {
  vertexOffset: 0,
  vertexStep: 2
};
class Ti {
  static startUp(t) {
    if (we)
      return oi("CubismFramework.startUp() is already done."), we;
    if (Live2DCubismCore._isStarted)
      return we = !0, !0;
    if (Live2DCubismCore._isStarted = !0, Ur = t, Ur && Live2DCubismCore.Logging.csmSetLogFunction(Ur.logFunction), we = !0, we) {
      const e = Live2DCubismCore.Version.csmGetVersion(), r = (e & 4278190080) >> 24, n = (e & 16711680) >> 16, s = e & 65535, a = e;
      oi("Live2D Cubism Core version: {0}.{1}.{2} ({3})", ("00" + r).slice(-2), ("00" + n).slice(-2), ("0000" + s).slice(-4), a);
    }
    return oi("CubismFramework.startUp() is complete."), we;
  }
  static cleanUp() {
    we = !1, Nr = !1, Ur = void 0;
  }
  static initialize() {
    if (!we) {
      ci("CubismFramework is not started.");
      return;
    }
    if (Nr) {
      ci("CubismFramework.initialize() skipped, already initialized.");
      return;
    }
    Nr = !0, oi("CubismFramework.initialize() is complete.");
  }
  static dispose() {
    if (!we) {
      ci("CubismFramework is not started.");
      return;
    }
    if (!Nr) {
      ci("CubismFramework.dispose() skipped, not initialized.");
      return;
    }
    yo.staticRelease(), Nr = !1, oi("CubismFramework.dispose() is complete.");
  }
  static isStarted() {
    return we;
  }
  static isInitialized() {
    return Nr;
  }
  static coreLogFunction(t) {
    Live2DCubismCore.Logging.csmGetLogFunction() && Live2DCubismCore.Logging.csmGetLogFunction()(t);
  }
  static getLoggingLevel() {
    return Ur != null ? Ur.loggingLevel : Cr.LogLevel_Off;
  }
  constructor() {
  }
}
var Cr = /* @__PURE__ */ ((i) => (i[i.LogLevel_Verbose = 0] = "LogLevel_Verbose", i[i.LogLevel_Debug = 1] = "LogLevel_Debug", i[i.LogLevel_Info = 2] = "LogLevel_Info", i[i.LogLevel_Warning = 3] = "LogLevel_Warning", i[i.LogLevel_Error = 4] = "LogLevel_Error", i[i.LogLevel_Off = 5] = "LogLevel_Off", i))(Cr || {});
const hn = () => {
};
function zl(i, ...t) {
  Fn.print(Cr.LogLevel_Debug, "[CSM][D]" + i + `
`, t);
}
function oi(i, ...t) {
  Fn.print(Cr.LogLevel_Info, "[CSM][I]" + i + `
`, t);
}
function ci(i, ...t) {
  Fn.print(Cr.LogLevel_Warning, "[CSM][W]" + i + `
`, t);
}
function Gr(i, ...t) {
  Fn.print(Cr.LogLevel_Error, "[CSM][E]" + i + `
`, t);
}
class Fn {
  static print(t, e, r) {
    if (t < Ti.getLoggingLevel())
      return;
    const n = Ti.coreLogFunction;
    if (!n)
      return;
    const s = e.replace(/{(\d+)}/g, (a, o) => r[o]);
    n(s);
  }
  static dumpBytes(t, e, r) {
    for (let n = 0; n < r; n++)
      n % 16 == 0 && n > 0 ? this.print(t, `
`) : n % 8 == 0 && n > 0 && this.print(t, "  "), this.print(t, "{0} ", [e[n] & 255]);
    this.print(t, `
`);
  }
  constructor() {
  }
}
class f0 {
  update() {
    this._model.update(), this._model.drawables.resetDynamicFlags();
  }
  getCanvasWidth() {
    return this._model == null ? 0 : this._model.canvasinfo.CanvasWidth / this._model.canvasinfo.PixelsPerUnit;
  }
  getCanvasHeight() {
    return this._model == null ? 0 : this._model.canvasinfo.CanvasHeight / this._model.canvasinfo.PixelsPerUnit;
  }
  saveParameters() {
    const t = this._model.parameters.count, e = this._savedParameters.length;
    for (let r = 0; r < t; ++r)
      r < e ? this._savedParameters[r] = this._parameterValues[r] : this._savedParameters.push(this._parameterValues[r]);
  }
  getModel() {
    return this._model;
  }
  getPartIndex(t) {
    let e;
    const r = this._model.parts.count;
    for (e = 0; e < r; ++e)
      if (t == this._partIds[e])
        return e;
    return t in this._notExistPartId ? this._notExistPartId[t] : (e = r + this._notExistPartId.length, this._notExistPartId[t] = e, this._notExistPartOpacities[e] = 0, e);
  }
  getPartCount() {
    return this._model.parts.count;
  }
  setPartOpacityByIndex(t, e) {
    if (t in this._notExistPartOpacities) {
      this._notExistPartOpacities[t] = e;
      return;
    }
    hn(0 <= t && t < this.getPartCount()), this._partOpacities[t] = e;
  }
  setPartOpacityById(t, e) {
    const r = this.getPartIndex(t);
    r < 0 || this.setPartOpacityByIndex(r, e);
  }
  getPartOpacityByIndex(t) {
    return t in this._notExistPartOpacities ? this._notExistPartOpacities[t] : (hn(0 <= t && t < this.getPartCount()), this._partOpacities[t]);
  }
  getPartOpacityById(t) {
    const e = this.getPartIndex(t);
    return e < 0 ? 0 : this.getPartOpacityByIndex(e);
  }
  getParameterIndex(t) {
    let e;
    const r = this._model.parameters.count;
    for (e = 0; e < r; ++e)
      if (t == this._parameterIds[e])
        return e;
    return t in this._notExistParameterId ? this._notExistParameterId[t] : (e = this._model.parameters.count + Object.keys(this._notExistParameterId).length, this._notExistParameterId[t] = e, this._notExistParameterValues[e] = 0, e);
  }
  getParameterCount() {
    return this._model.parameters.count;
  }
  getParameterMaximumValue(t) {
    return this._model.parameters.maximumValues[t];
  }
  getParameterMinimumValue(t) {
    return this._model.parameters.minimumValues[t];
  }
  getParameterDefaultValue(t) {
    return this._model.parameters.defaultValues[t];
  }
  getParameterValueByIndex(t) {
    return t in this._notExistParameterValues ? this._notExistParameterValues[t] : (hn(0 <= t && t < this.getParameterCount()), this._parameterValues[t]);
  }
  getParameterValueById(t) {
    const e = this.getParameterIndex(t);
    return this.getParameterValueByIndex(e);
  }
  setParameterValueByIndex(t, e, r = 1) {
    if (t in this._notExistParameterValues) {
      this._notExistParameterValues[t] = r == 1 ? e : this._notExistParameterValues[t] * (1 - r) + e * r;
      return;
    }
    hn(0 <= t && t < this.getParameterCount()), this._model.parameters.maximumValues[t] < e && (e = this._model.parameters.maximumValues[t]), this._model.parameters.minimumValues[t] > e && (e = this._model.parameters.minimumValues[t]), this._parameterValues[t] = r == 1 ? e : this._parameterValues[t] = this._parameterValues[t] * (1 - r) + e * r;
  }
  setParameterValueById(t, e, r = 1) {
    const n = this.getParameterIndex(t);
    this.setParameterValueByIndex(n, e, r);
  }
  addParameterValueByIndex(t, e, r = 1) {
    this.setParameterValueByIndex(t, this.getParameterValueByIndex(t) + e * r);
  }
  addParameterValueById(t, e, r = 1) {
    const n = this.getParameterIndex(t);
    this.addParameterValueByIndex(n, e, r);
  }
  multiplyParameterValueById(t, e, r = 1) {
    const n = this.getParameterIndex(t);
    this.multiplyParameterValueByIndex(n, e, r);
  }
  multiplyParameterValueByIndex(t, e, r = 1) {
    this.setParameterValueByIndex(t, this.getParameterValueByIndex(t) * (1 + (e - 1) * r));
  }
  getDrawableIds() {
    return this._drawableIds.slice();
  }
  getDrawableIndex(t) {
    const e = this._model.drawables.count;
    for (let r = 0; r < e; ++r)
      if (this._drawableIds[r] == t)
        return r;
    return -1;
  }
  getDrawableCount() {
    return this._model.drawables.count;
  }
  getDrawableId(t) {
    return this._model.drawables.ids[t];
  }
  getDrawableRenderOrders() {
    return this._model.drawables.renderOrders;
  }
  getDrawableTextureIndices(t) {
    return this._model.drawables.textureIndices[t];
  }
  getDrawableDynamicFlagVertexPositionsDidChange(t) {
    const e = this._model.drawables.dynamicFlags;
    return Live2DCubismCore.Utils.hasVertexPositionsDidChangeBit(e[t]);
  }
  getDrawableVertexIndexCount(t) {
    return this._model.drawables.indexCounts[t];
  }
  getDrawableVertexCount(t) {
    return this._model.drawables.vertexCounts[t];
  }
  getDrawableVertices(t) {
    return this.getDrawableVertexPositions(t);
  }
  getDrawableVertexIndices(t) {
    return this._model.drawables.indices[t];
  }
  getDrawableVertexPositions(t) {
    return this._model.drawables.vertexPositions[t];
  }
  getDrawableVertexUvs(t) {
    return this._model.drawables.vertexUvs[t];
  }
  getDrawableOpacity(t) {
    return this._model.drawables.opacities[t];
  }
  getDrawableCulling(t) {
    const e = this._model.drawables.constantFlags;
    return !Live2DCubismCore.Utils.hasIsDoubleSidedBit(e[t]);
  }
  getDrawableBlendMode(t) {
    const e = this._model.drawables.constantFlags;
    return Live2DCubismCore.Utils.hasBlendAdditiveBit(e[t]) ? Qe.CubismBlendMode_Additive : Live2DCubismCore.Utils.hasBlendMultiplicativeBit(e[t]) ? Qe.CubismBlendMode_Multiplicative : Qe.CubismBlendMode_Normal;
  }
  getDrawableInvertedMaskBit(t) {
    const e = this._model.drawables.constantFlags;
    return Live2DCubismCore.Utils.hasIsInvertedMaskBit(e[t]);
  }
  getDrawableMasks() {
    return this._model.drawables.masks;
  }
  getDrawableMaskCounts() {
    return this._model.drawables.maskCounts;
  }
  isUsingMasking() {
    for (let t = 0; t < this._model.drawables.count; ++t)
      if (!(this._model.drawables.maskCounts[t] <= 0))
        return !0;
    return !1;
  }
  getDrawableDynamicFlagIsVisible(t) {
    const e = this._model.drawables.dynamicFlags;
    return Live2DCubismCore.Utils.hasIsVisibleBit(e[t]);
  }
  getDrawableDynamicFlagVisibilityDidChange(t) {
    const e = this._model.drawables.dynamicFlags;
    return Live2DCubismCore.Utils.hasVisibilityDidChangeBit(e[t]);
  }
  getDrawableDynamicFlagOpacityDidChange(t) {
    const e = this._model.drawables.dynamicFlags;
    return Live2DCubismCore.Utils.hasOpacityDidChangeBit(e[t]);
  }
  getDrawableDynamicFlagRenderOrderDidChange(t) {
    const e = this._model.drawables.dynamicFlags;
    return Live2DCubismCore.Utils.hasRenderOrderDidChangeBit(e[t]);
  }
  loadParameters() {
    let t = this._model.parameters.count;
    const e = this._savedParameters.length;
    t > e && (t = e);
    for (let r = 0; r < t; ++r)
      this._parameterValues[r] = this._savedParameters[r];
  }
  initialize() {
    this._parameterValues = this._model.parameters.values, this._partOpacities = this._model.parts.opacities, this._parameterMaximumValues = this._model.parameters.maximumValues, this._parameterMinimumValues = this._model.parameters.minimumValues;
    {
      const t = this._model.parameters.ids, e = this._model.parameters.count;
      for (let r = 0; r < e; ++r)
        this._parameterIds.push(t[r]);
    }
    {
      const t = this._model.parts.ids, e = this._model.parts.count;
      for (let r = 0; r < e; ++r)
        this._partIds.push(t[r]);
    }
    {
      const t = this._model.drawables.ids, e = this._model.drawables.count;
      for (let r = 0; r < e; ++r)
        this._drawableIds.push(t[r]);
    }
  }
  constructor(t) {
    this._model = t, this._savedParameters = [], this._parameterIds = [], this._drawableIds = [], this._partIds = [], this._notExistPartId = {}, this._notExistParameterId = {}, this._notExistParameterValues = {}, this._notExistPartOpacities = {}, this.initialize();
  }
  release() {
    this._model.release(), this._model = void 0;
  }
}
class xo {
  static create(t) {
    const e = Live2DCubismCore.Moc.fromArrayBuffer(t);
    if (e)
      return new xo(e);
    throw new Error("Unknown error");
  }
  createModel() {
    let t;
    const e = Live2DCubismCore.Model.fromMoc(this._moc);
    if (e)
      return t = new f0(e), ++this._modelCount, t;
    throw new Error("Unknown error");
  }
  deleteModel(t) {
    t != null && --this._modelCount;
  }
  constructor(t) {
    this._moc = t, this._modelCount = 0;
  }
  release() {
    this._moc._release(), this._moc = void 0;
  }
}
class uc {
  constructor() {
    this._fadeInSeconds = -1, this._fadeOutSeconds = -1, this._weight = 1, this._offsetSeconds = 0, this._firedEventValues = [];
  }
  release() {
    this._weight = 0;
  }
  updateParameters(t, e, r) {
    if (!e.isAvailable() || e.isFinished())
      return;
    if (!e.isStarted()) {
      e.setIsStarted(!0), e.setStartTime(r - this._offsetSeconds), e.setFadeInStartTime(r);
      const o = this.getDuration();
      e.getEndTime() < 0 && e.setEndTime(o <= 0 ? -1 : e.getStartTime() + o);
    }
    let n = this._weight;
    const s = this._fadeInSeconds == 0 ? 1 : xt.getEasingSine((r - e.getFadeInStartTime()) / this._fadeInSeconds), a = this._fadeOutSeconds == 0 || e.getEndTime() < 0 ? 1 : xt.getEasingSine((e.getEndTime() - r) / this._fadeOutSeconds);
    n = n * s * a, e.setState(r, n), this.doUpdateParameters(t, r, n, e), e.getEndTime() > 0 && e.getEndTime() < r && e.setIsFinished(!0);
  }
  setFadeInTime(t) {
    this._fadeInSeconds = t;
  }
  setFadeOutTime(t) {
    this._fadeOutSeconds = t;
  }
  getFadeOutTime() {
    return this._fadeOutSeconds;
  }
  getFadeInTime() {
    return this._fadeInSeconds;
  }
  setWeight(t) {
    this._weight = t;
  }
  getWeight() {
    return this._weight;
  }
  getDuration() {
    return -1;
  }
  getLoopDuration() {
    return -1;
  }
  setOffsetTime(t) {
    this._offsetSeconds = t;
  }
  getFiredEvent(t, e) {
    return this._firedEventValues;
  }
  setFinishedMotionHandler(t) {
    this._onFinishedMotion = t;
  }
  getFinishedMotionHandler() {
    return this._onFinishedMotion;
  }
}
const Yl = 1;
class bo extends uc {
  constructor() {
    super(), this._parameters = [];
  }
  static create(t) {
    const e = new bo(), r = t.FadeInTime, n = t.FadeOutTime;
    e.setFadeInTime(r !== void 0 ? r : Yl), e.setFadeOutTime(n !== void 0 ? n : Yl);
    const s = t.Parameters || [];
    for (let a = 0; a < s.length; ++a) {
      const o = s[a], h = o.Id, l = o.Value;
      let u;
      switch (o.Blend) {
        case "Multiply":
          u = _r.ExpressionBlendType_Multiply;
          break;
        case "Overwrite":
          u = _r.ExpressionBlendType_Overwrite;
          break;
        case "Add":
        default:
          u = _r.ExpressionBlendType_Add;
          break;
      }
      const c = {
        parameterId: h,
        blendType: u,
        value: l
      };
      e._parameters.push(c);
    }
    return e;
  }
  doUpdateParameters(t, e, r, n) {
    for (let s = 0; s < this._parameters.length; ++s) {
      const a = this._parameters[s];
      switch (a.blendType) {
        case _r.ExpressionBlendType_Add: {
          t.addParameterValueById(a.parameterId, a.value, r);
          break;
        }
        case _r.ExpressionBlendType_Multiply: {
          t.multiplyParameterValueById(a.parameterId, a.value, r);
          break;
        }
        case _r.ExpressionBlendType_Overwrite: {
          t.setParameterValueById(a.parameterId, a.value, r);
          break;
        }
      }
    }
  }
}
var _r = /* @__PURE__ */ ((i) => (i[i.ExpressionBlendType_Add = 0] = "ExpressionBlendType_Add", i[i.ExpressionBlendType_Multiply = 1] = "ExpressionBlendType_Multiply", i[i.ExpressionBlendType_Overwrite = 2] = "ExpressionBlendType_Overwrite", i))(_r || {}), Ei;
((i) => {
  i.supportMoreMaskDivisions = !0, i.setOpacityFromMotion = !1;
})(Ei || (Ei = {}));
var yr = /* @__PURE__ */ ((i) => (i[i.CubismMotionCurveTarget_Model = 0] = "CubismMotionCurveTarget_Model", i[i.CubismMotionCurveTarget_Parameter = 1] = "CubismMotionCurveTarget_Parameter", i[i.CubismMotionCurveTarget_PartOpacity = 2] = "CubismMotionCurveTarget_PartOpacity", i))(yr || {}), Pe = /* @__PURE__ */ ((i) => (i[i.CubismMotionSegmentType_Linear = 0] = "CubismMotionSegmentType_Linear", i[i.CubismMotionSegmentType_Bezier = 1] = "CubismMotionSegmentType_Bezier", i[i.CubismMotionSegmentType_Stepped = 2] = "CubismMotionSegmentType_Stepped", i[i.CubismMotionSegmentType_InverseStepped = 3] = "CubismMotionSegmentType_InverseStepped", i))(Pe || {});
class Ze {
  constructor(t = 0, e = 0) {
    this.time = t, this.value = e;
  }
}
class d0 {
  constructor() {
    this.basePointIndex = 0, this.segmentType = 0;
  }
}
class p0 {
  constructor() {
    this.id = "", this.type = 0, this.segmentCount = 0, this.baseSegmentIndex = 0, this.fadeInTime = 0, this.fadeOutTime = 0;
  }
}
class v0 {
  constructor() {
    this.fireTime = 0, this.value = "";
  }
}
class m0 {
  constructor() {
    this.duration = 0, this.loop = !1, this.curveCount = 0, this.eventCount = 0, this.fps = 0, this.curves = [], this.segments = [], this.points = [], this.events = [];
  }
}
class cc {
  constructor(t) {
    this._json = t;
  }
  release() {
    this._json = void 0;
  }
  getMotionDuration() {
    return this._json.Meta.Duration;
  }
  isMotionLoop() {
    return this._json.Meta.Loop || !1;
  }
  getEvaluationOptionFlag(t) {
    return To.EvaluationOptionFlag_AreBeziersRistricted == t ? !!this._json.Meta.AreBeziersRestricted : !1;
  }
  getMotionCurveCount() {
    return this._json.Meta.CurveCount;
  }
  getMotionFps() {
    return this._json.Meta.Fps;
  }
  getMotionTotalSegmentCount() {
    return this._json.Meta.TotalSegmentCount;
  }
  getMotionTotalPointCount() {
    return this._json.Meta.TotalPointCount;
  }
  getMotionFadeInTime() {
    return this._json.Meta.FadeInTime;
  }
  getMotionFadeOutTime() {
    return this._json.Meta.FadeOutTime;
  }
  getMotionCurveTarget(t) {
    return this._json.Curves[t].Target;
  }
  getMotionCurveId(t) {
    return this._json.Curves[t].Id;
  }
  getMotionCurveFadeInTime(t) {
    return this._json.Curves[t].FadeInTime;
  }
  getMotionCurveFadeOutTime(t) {
    return this._json.Curves[t].FadeOutTime;
  }
  getMotionCurveSegmentCount(t) {
    return this._json.Curves[t].Segments.length;
  }
  getMotionCurveSegment(t, e) {
    return this._json.Curves[t].Segments[e];
  }
  getEventCount() {
    return this._json.Meta.UserDataCount || 0;
  }
  getTotalEventValueSize() {
    return this._json.Meta.TotalUserDataSize;
  }
  getEventTime(t) {
    return this._json.UserData[t].Time;
  }
  getEventValue(t) {
    return this._json.UserData[t].Value;
  }
}
var To = /* @__PURE__ */ ((i) => (i[i.EvaluationOptionFlag_AreBeziersRistricted = 0] = "EvaluationOptionFlag_AreBeziersRistricted", i))(To || {});
const g0 = "EyeBlink", _0 = "LipSync", y0 = "Model", x0 = "Parameter", b0 = "PartOpacity", T0 = !1;
function se(i, t, e) {
  const r = new Ze();
  return r.time = i.time + (t.time - i.time) * e, r.value = i.value + (t.value - i.value) * e, r;
}
function E0(i, t) {
  let e = (t - i[0].time) / (i[1].time - i[0].time);
  return e < 0 && (e = 0), i[0].value + (i[1].value - i[0].value) * e;
}
function S0(i, t) {
  let e = (t - i[0].time) / (i[3].time - i[0].time);
  e < 0 && (e = 0);
  const r = se(i[0], i[1], e), n = se(i[1], i[2], e), s = se(i[2], i[3], e), a = se(r, n, e), o = se(n, s, e);
  return se(a, o, e).value;
}
function w0(i, t) {
  const e = t, r = i[0].time, n = i[3].time, s = i[1].time, a = i[2].time, o = n - 3 * a + 3 * s - r, h = 3 * a - 6 * s + 3 * r, l = 3 * s - 3 * r, u = r - e, c = xt.cardanoAlgorithmForBezier(o, h, l, u), f = se(i[0], i[1], c), p = se(i[1], i[2], c), v = se(i[2], i[3], c), m = se(f, p, c), d = se(p, v, c);
  return se(m, d, c).value;
}
function P0(i, t) {
  return i[0].value;
}
function M0(i, t) {
  return i[1].value;
}
function _a(i, t, e) {
  const r = i.curves[t];
  let n = -1;
  const s = r.baseSegmentIndex + r.segmentCount;
  let a = 0;
  for (let h = r.baseSegmentIndex; h < s; ++h)
    if (a = i.segments[h].basePointIndex + (i.segments[h].segmentType == Pe.CubismMotionSegmentType_Bezier ? 3 : 1), i.points[a].time > e) {
      n = h;
      break;
    }
  if (n == -1)
    return i.points[a].value;
  const o = i.segments[n];
  return o.evaluate(i.points.slice(o.basePointIndex), e);
}
class Eo extends uc {
  constructor() {
    super(), this._eyeBlinkParameterIds = [], this._lipSyncParameterIds = [], this._sourceFrameRate = 30, this._loopDurationSeconds = -1, this._isLoop = !1, this._isLoopFadeIn = !0, this._lastWeight = 0;
  }
  static create(t, e) {
    const r = new Eo();
    return r.parse(t), r._sourceFrameRate = r._motionData.fps, r._loopDurationSeconds = r._motionData.duration, r._onFinishedMotion = e, r;
  }
  doUpdateParameters(t, e, r, n) {
    this._modelCurveIdEyeBlink == null && (this._modelCurveIdEyeBlink = g0), this._modelCurveIdLipSync == null && (this._modelCurveIdLipSync = _0);
    let s = e - n.getStartTime();
    s < 0 && (s = 0);
    let a = Number.MAX_VALUE, o = Number.MAX_VALUE;
    const h = 64;
    let l = 0, u = 0;
    this._eyeBlinkParameterIds.length > h && zl("too many eye blink targets : {0}", this._eyeBlinkParameterIds.length), this._lipSyncParameterIds.length > h && zl("too many lip sync targets : {0}", this._lipSyncParameterIds.length);
    const c = this._fadeInSeconds <= 0 ? 1 : xt.getEasingSine((e - n.getFadeInStartTime()) / this._fadeInSeconds), f = this._fadeOutSeconds <= 0 || n.getEndTime() < 0 ? 1 : xt.getEasingSine((n.getEndTime() - e) / this._fadeOutSeconds);
    let p, v, m, d = s;
    if (this._isLoop)
      for (; d > this._motionData.duration; )
        d -= this._motionData.duration;
    const x = this._motionData.curves;
    for (v = 0; v < this._motionData.curveCount && x[v].type == yr.CubismMotionCurveTarget_Model; ++v)
      p = _a(this._motionData, v, d), x[v].id == this._modelCurveIdEyeBlink ? o = p : x[v].id == this._modelCurveIdLipSync && (a = p);
    for (; v < this._motionData.curveCount && x[v].type == yr.CubismMotionCurveTarget_Parameter; ++v) {
      if (m = t.getParameterIndex(x[v].id), m == -1)
        continue;
      const S = t.getParameterValueByIndex(m);
      if (p = _a(this._motionData, v, d), o != Number.MAX_VALUE) {
        for (let D = 0; D < this._eyeBlinkParameterIds.length && D < h; ++D)
          if (this._eyeBlinkParameterIds[D] == x[v].id) {
            p *= o, u |= 1 << D;
            break;
          }
      }
      if (a != Number.MAX_VALUE) {
        for (let D = 0; D < this._lipSyncParameterIds.length && D < h; ++D)
          if (this._lipSyncParameterIds[D] == x[v].id) {
            p += a, l |= 1 << D;
            break;
          }
      }
      let C;
      if (x[v].fadeInTime < 0 && x[v].fadeOutTime < 0)
        C = S + (p - S) * r;
      else {
        let D, y;
        x[v].fadeInTime < 0 ? D = c : D = x[v].fadeInTime == 0 ? 1 : xt.getEasingSine((e - n.getFadeInStartTime()) / x[v].fadeInTime), x[v].fadeOutTime < 0 ? y = f : y = x[v].fadeOutTime == 0 || n.getEndTime() < 0 ? 1 : xt.getEasingSine((n.getEndTime() - e) / x[v].fadeOutTime);
        const b = this._weight * D * y;
        C = S + (p - S) * b;
      }
      t.setParameterValueByIndex(m, C, 1);
    }
    {
      if (o != Number.MAX_VALUE)
        for (let S = 0; S < this._eyeBlinkParameterIds.length && S < h; ++S) {
          const C = t.getParameterValueById(this._eyeBlinkParameterIds[S]);
          if (u >> S & 1)
            continue;
          const D = C + (o - C) * r;
          t.setParameterValueById(this._eyeBlinkParameterIds[S], D);
        }
      if (a != Number.MAX_VALUE)
        for (let S = 0; S < this._lipSyncParameterIds.length && S < h; ++S) {
          const C = t.getParameterValueById(this._lipSyncParameterIds[S]);
          if (l >> S & 1)
            continue;
          const D = C + (a - C) * r;
          t.setParameterValueById(this._lipSyncParameterIds[S], D);
        }
    }
    for (; v < this._motionData.curveCount && x[v].type == yr.CubismMotionCurveTarget_PartOpacity; ++v)
      if (p = _a(this._motionData, v, d), Ei.setOpacityFromMotion)
        t.setPartOpacityById(x[v].id, p);
      else {
        if (m = t.getParameterIndex(x[v].id), m == -1)
          continue;
        t.setParameterValueByIndex(m, p);
      }
    s >= this._motionData.duration && (this._isLoop ? (n.setStartTime(e), this._isLoopFadeIn && n.setFadeInStartTime(e)) : (this._onFinishedMotion && this._onFinishedMotion(this), n.setIsFinished(!0))), this._lastWeight = r;
  }
  setIsLoop(t) {
    this._isLoop = t;
  }
  isLoop() {
    return this._isLoop;
  }
  setIsLoopFadeIn(t) {
    this._isLoopFadeIn = t;
  }
  isLoopFadeIn() {
    return this._isLoopFadeIn;
  }
  getDuration() {
    return this._isLoop ? -1 : this._loopDurationSeconds;
  }
  getLoopDuration() {
    return this._loopDurationSeconds;
  }
  setParameterFadeInTime(t, e) {
    const r = this._motionData.curves;
    for (let n = 0; n < this._motionData.curveCount; ++n)
      if (t == r[n].id) {
        r[n].fadeInTime = e;
        return;
      }
  }
  setParameterFadeOutTime(t, e) {
    const r = this._motionData.curves;
    for (let n = 0; n < this._motionData.curveCount; ++n)
      if (t == r[n].id) {
        r[n].fadeOutTime = e;
        return;
      }
  }
  getParameterFadeInTime(t) {
    const e = this._motionData.curves;
    for (let r = 0; r < this._motionData.curveCount; ++r)
      if (t == e[r].id)
        return e[r].fadeInTime;
    return -1;
  }
  getParameterFadeOutTime(t) {
    const e = this._motionData.curves;
    for (let r = 0; r < this._motionData.curveCount; ++r)
      if (t == e[r].id)
        return e[r].fadeOutTime;
    return -1;
  }
  setEffectIds(t, e) {
    this._eyeBlinkParameterIds = t, this._lipSyncParameterIds = e;
  }
  release() {
    this._motionData = void 0;
  }
  parse(t) {
    this._motionData = new m0();
    let e = new cc(t);
    this._motionData.duration = e.getMotionDuration(), this._motionData.loop = e.isMotionLoop(), this._motionData.curveCount = e.getMotionCurveCount(), this._motionData.fps = e.getMotionFps(), this._motionData.eventCount = e.getEventCount();
    const r = e.getEvaluationOptionFlag(To.EvaluationOptionFlag_AreBeziersRistricted), n = e.getMotionFadeInTime(), s = e.getMotionFadeOutTime();
    n !== void 0 ? this._fadeInSeconds = n < 0 ? 1 : n : this._fadeInSeconds = 1, s !== void 0 ? this._fadeOutSeconds = s < 0 ? 1 : s : this._fadeOutSeconds = 1, this._motionData.curves = Array.from({ length: this._motionData.curveCount }).map(() => new p0()), this._motionData.segments = Array.from({ length: e.getMotionTotalSegmentCount() }).map(() => new d0()), this._motionData.events = Array.from({ length: this._motionData.eventCount }).map(() => new v0()), this._motionData.points = [];
    let a = 0, o = 0;
    for (let h = 0; h < this._motionData.curveCount; ++h) {
      const l = this._motionData.curves[h];
      switch (e.getMotionCurveTarget(h)) {
        case y0:
          l.type = yr.CubismMotionCurveTarget_Model;
          break;
        case x0:
          l.type = yr.CubismMotionCurveTarget_Parameter;
          break;
        case b0:
          l.type = yr.CubismMotionCurveTarget_PartOpacity;
          break;
        default:
          ci('Warning : Unable to get segment type from Curve! The number of "CurveCount" may be incorrect!');
      }
      l.id = e.getMotionCurveId(h), l.baseSegmentIndex = o;
      const u = e.getMotionCurveFadeInTime(h), c = e.getMotionCurveFadeOutTime(h);
      l.fadeInTime = u !== void 0 ? u : -1, l.fadeOutTime = c !== void 0 ? c : -1;
      for (let f = 0; f < e.getMotionCurveSegmentCount(h); ) {
        switch (f == 0 ? (this._motionData.segments[o].basePointIndex = a, this._motionData.points[a] = new Ze(e.getMotionCurveSegment(h, f), e.getMotionCurveSegment(h, f + 1)), a += 1, f += 2) : this._motionData.segments[o].basePointIndex = a - 1, e.getMotionCurveSegment(h, f)) {
          case Pe.CubismMotionSegmentType_Linear: {
            this._motionData.segments[o].segmentType = Pe.CubismMotionSegmentType_Linear, this._motionData.segments[o].evaluate = E0, this._motionData.points[a] = new Ze(e.getMotionCurveSegment(h, f + 1), e.getMotionCurveSegment(h, f + 2)), a += 1, f += 3;
            break;
          }
          case Pe.CubismMotionSegmentType_Bezier: {
            this._motionData.segments[o].segmentType = Pe.CubismMotionSegmentType_Bezier, r || T0 ? this._motionData.segments[o].evaluate = S0 : this._motionData.segments[o].evaluate = w0, this._motionData.points[a] = new Ze(e.getMotionCurveSegment(h, f + 1), e.getMotionCurveSegment(h, f + 2)), this._motionData.points[a + 1] = new Ze(e.getMotionCurveSegment(h, f + 3), e.getMotionCurveSegment(h, f + 4)), this._motionData.points[a + 2] = new Ze(e.getMotionCurveSegment(h, f + 5), e.getMotionCurveSegment(h, f + 6)), a += 3, f += 7;
            break;
          }
          case Pe.CubismMotionSegmentType_Stepped: {
            this._motionData.segments[o].segmentType = Pe.CubismMotionSegmentType_Stepped, this._motionData.segments[o].evaluate = P0, this._motionData.points[a] = new Ze(e.getMotionCurveSegment(h, f + 1), e.getMotionCurveSegment(h, f + 2)), a += 1, f += 3;
            break;
          }
          case Pe.CubismMotionSegmentType_InverseStepped: {
            this._motionData.segments[o].segmentType = Pe.CubismMotionSegmentType_InverseStepped, this._motionData.segments[o].evaluate = M0, this._motionData.points[a] = new Ze(e.getMotionCurveSegment(h, f + 1), e.getMotionCurveSegment(h, f + 2)), a += 1, f += 3;
            break;
          }
        }
        ++l.segmentCount, ++o;
      }
      this._motionData.curves.push(l);
    }
    for (let h = 0; h < e.getEventCount(); ++h)
      this._motionData.events[h].fireTime = e.getEventTime(h), this._motionData.events[h].value = e.getEventValue(h);
    e.release();
  }
  getFiredEvent(t, e) {
    this._firedEventValues.length = 0;
    for (let r = 0; r < this._motionData.eventCount; ++r)
      this._motionData.events[r].fireTime > t && this._motionData.events[r].fireTime <= e && this._firedEventValues.push(this._motionData.events[r].value);
    return this._firedEventValues;
  }
}
class C0 {
  constructor() {
    this._autoDelete = !1, this._available = !0, this._finished = !1, this._started = !1, this._startTimeSeconds = -1, this._fadeInStartTimeSeconds = 0, this._endTimeSeconds = -1, this._stateTimeSeconds = 0, this._stateWeight = 0, this._lastEventCheckSeconds = 0, this._motionQueueEntryHandle = this, this._fadeOutSeconds = 0, this._isTriggeredFadeOut = !1;
  }
  release() {
    this._autoDelete && this._motion && this._motion.release();
  }
  setFadeOut(t) {
    this._fadeOutSeconds = t, this._isTriggeredFadeOut = !0;
  }
  startFadeOut(t, e) {
    const r = e + t;
    this._isTriggeredFadeOut = !0, (this._endTimeSeconds < 0 || r < this._endTimeSeconds) && (this._endTimeSeconds = r);
  }
  isFinished() {
    return this._finished;
  }
  isStarted() {
    return this._started;
  }
  getStartTime() {
    return this._startTimeSeconds;
  }
  getFadeInStartTime() {
    return this._fadeInStartTimeSeconds;
  }
  getEndTime() {
    return this._endTimeSeconds;
  }
  setStartTime(t) {
    this._startTimeSeconds = t;
  }
  setFadeInStartTime(t) {
    this._fadeInStartTimeSeconds = t;
  }
  setEndTime(t) {
    this._endTimeSeconds = t;
  }
  setIsFinished(t) {
    this._finished = t;
  }
  setIsStarted(t) {
    this._started = t;
  }
  isAvailable() {
    return this._available;
  }
  setIsAvailable(t) {
    this._available = t;
  }
  setState(t, e) {
    this._stateTimeSeconds = t, this._stateWeight = e;
  }
  getStateTime() {
    return this._stateTimeSeconds;
  }
  getStateWeight() {
    return this._stateWeight;
  }
  getLastCheckEventSeconds() {
    return this._lastEventCheckSeconds;
  }
  setLastCheckEventSeconds(t) {
    this._lastEventCheckSeconds = t;
  }
  isTriggeredFadeOut() {
    return this._isTriggeredFadeOut;
  }
  getFadeOutSeconds() {
    return this._fadeOutSeconds;
  }
}
class fc {
  constructor() {
    this._userTimeSeconds = 0, this._eventCustomData = null, this._motions = [];
  }
  release() {
    for (let t = 0; t < this._motions.length; ++t)
      this._motions[t] && this._motions[t].release();
    this._motions = void 0;
  }
  startMotion(t, e, r) {
    if (t == null)
      return A0;
    let n;
    for (let s = 0; s < this._motions.length; ++s)
      n = this._motions[s], n != null && n.setFadeOut(n._motion.getFadeOutTime());
    return n = new C0(), n._autoDelete = e, n._motion = t, this._motions.push(n), n._motionQueueEntryHandle;
  }
  isFinished() {
    let t = 0;
    for (; t < this._motions.length; ) {
      const e = this._motions[t];
      if (e == null) {
        this._motions.splice(t, 1);
        continue;
      }
      if (e._motion == null) {
        e.release(), this._motions.splice(t, 1);
        continue;
      }
      if (!e.isFinished())
        return !1;
      t++;
    }
    return !0;
  }
  isFinishedByHandle(t) {
    for (let e = 0; e < this._motions.length; e++) {
      const r = this._motions[e];
      if (r != null && r._motionQueueEntryHandle == t && !r.isFinished())
        return !1;
    }
    return !0;
  }
  stopAllMotions() {
    for (let t = 0; t < this._motions.length; t++) {
      const e = this._motions[t];
      e != null && e.release();
    }
    this._motions = [];
  }
  getCubismMotionQueueEntry(t) {
    return this._motions.find((e) => e != null && e._motionQueueEntryHandle == t);
  }
  setEventCallback(t, e = null) {
    this._eventCallBack = t, this._eventCustomData = e;
  }
  doUpdateMotion(t, e) {
    let r = !1, n = 0;
    for (; n < this._motions.length; ) {
      const s = this._motions[n];
      if (s == null) {
        this._motions.splice(n, 1);
        continue;
      }
      const a = s._motion;
      if (a == null) {
        s.release(), this._motions.splice(n, 1);
        continue;
      }
      a.updateParameters(t, s, e), r = !0;
      const o = a.getFiredEvent(s.getLastCheckEventSeconds() - s.getStartTime(), e - s.getStartTime());
      for (let h = 0; h < o.length; ++h)
        this._eventCallBack(this, o[h], this._eventCustomData);
      s.setLastCheckEventSeconds(e), s.isFinished() ? (s.release(), this._motions.splice(n, 1)) : (s.isTriggeredFadeOut() && s.startFadeOut(s.getFadeOutSeconds(), e), n++);
    }
    return r;
  }
}
const A0 = -1;
var eo = /* @__PURE__ */ ((i) => (i[i.CubismPhysicsTargetType_Parameter = 0] = "CubismPhysicsTargetType_Parameter", i))(eo || {}), xr = /* @__PURE__ */ ((i) => (i[i.CubismPhysicsSource_X = 0] = "CubismPhysicsSource_X", i[i.CubismPhysicsSource_Y = 1] = "CubismPhysicsSource_Y", i[i.CubismPhysicsSource_Angle = 2] = "CubismPhysicsSource_Angle", i))(xr || {});
class I0 {
  constructor() {
    this.initialPosition = new ut(0, 0), this.position = new ut(0, 0), this.lastPosition = new ut(0, 0), this.lastGravity = new ut(0, 0), this.force = new ut(0, 0), this.velocity = new ut(0, 0);
  }
}
class R0 {
  constructor() {
    this.normalizationPosition = {}, this.normalizationAngle = {};
  }
}
class O0 {
  constructor() {
    this.source = {};
  }
}
class D0 {
  constructor() {
    this.destination = {}, this.translationScale = new ut(0, 0);
  }
}
class F0 {
  constructor() {
    this.settings = [], this.inputs = [], this.outputs = [], this.particles = [], this.gravity = new ut(0, 0), this.wind = new ut(0, 0);
  }
}
class L0 {
  constructor(t) {
    this._json = t;
  }
  release() {
    this._json = void 0;
  }
  getGravity() {
    const t = new ut(0, 0);
    return t.x = this._json.Meta.EffectiveForces.Gravity.X, t.y = this._json.Meta.EffectiveForces.Gravity.Y, t;
  }
  getWind() {
    const t = new ut(0, 0);
    return t.x = this._json.Meta.EffectiveForces.Wind.X, t.y = this._json.Meta.EffectiveForces.Wind.Y, t;
  }
  getSubRigCount() {
    return this._json.Meta.PhysicsSettingCount;
  }
  getTotalInputCount() {
    return this._json.Meta.TotalInputCount;
  }
  getTotalOutputCount() {
    return this._json.Meta.TotalOutputCount;
  }
  getVertexCount() {
    return this._json.Meta.VertexCount;
  }
  getNormalizationPositionMinimumValue(t) {
    return this._json.PhysicsSettings[t].Normalization.Position.Minimum;
  }
  getNormalizationPositionMaximumValue(t) {
    return this._json.PhysicsSettings[t].Normalization.Position.Maximum;
  }
  getNormalizationPositionDefaultValue(t) {
    return this._json.PhysicsSettings[t].Normalization.Position.Default;
  }
  getNormalizationAngleMinimumValue(t) {
    return this._json.PhysicsSettings[t].Normalization.Angle.Minimum;
  }
  getNormalizationAngleMaximumValue(t) {
    return this._json.PhysicsSettings[t].Normalization.Angle.Maximum;
  }
  getNormalizationAngleDefaultValue(t) {
    return this._json.PhysicsSettings[t].Normalization.Angle.Default;
  }
  getInputCount(t) {
    return this._json.PhysicsSettings[t].Input.length;
  }
  getInputWeight(t, e) {
    return this._json.PhysicsSettings[t].Input[e].Weight;
  }
  getInputReflect(t, e) {
    return this._json.PhysicsSettings[t].Input[e].Reflect;
  }
  getInputType(t, e) {
    return this._json.PhysicsSettings[t].Input[e].Type;
  }
  getInputSourceId(t, e) {
    return this._json.PhysicsSettings[t].Input[e].Source.Id;
  }
  getOutputCount(t) {
    return this._json.PhysicsSettings[t].Output.length;
  }
  getOutputVertexIndex(t, e) {
    return this._json.PhysicsSettings[t].Output[e].VertexIndex;
  }
  getOutputAngleScale(t, e) {
    return this._json.PhysicsSettings[t].Output[e].Scale;
  }
  getOutputWeight(t, e) {
    return this._json.PhysicsSettings[t].Output[e].Weight;
  }
  getOutputDestinationId(t, e) {
    return this._json.PhysicsSettings[t].Output[e].Destination.Id;
  }
  getOutputType(t, e) {
    return this._json.PhysicsSettings[t].Output[e].Type;
  }
  getOutputReflect(t, e) {
    return this._json.PhysicsSettings[t].Output[e].Reflect;
  }
  getParticleCount(t) {
    return this._json.PhysicsSettings[t].Vertices.length;
  }
  getParticleMobility(t, e) {
    return this._json.PhysicsSettings[t].Vertices[e].Mobility;
  }
  getParticleDelay(t, e) {
    return this._json.PhysicsSettings[t].Vertices[e].Delay;
  }
  getParticleAcceleration(t, e) {
    return this._json.PhysicsSettings[t].Vertices[e].Acceleration;
  }
  getParticleRadius(t, e) {
    return this._json.PhysicsSettings[t].Vertices[e].Radius;
  }
  getParticlePosition(t, e) {
    const r = new ut(0, 0);
    return r.x = this._json.PhysicsSettings[t].Vertices[e].Position.X, r.y = this._json.PhysicsSettings[t].Vertices[e].Position.Y, r;
  }
}
const Wl = "X", ql = "Y", $l = "Angle", B0 = 5, dc = 100, N0 = 1e-3;
class So {
  static create(t) {
    const e = new So();
    return e.parse(t), e._physicsRig.gravity.y = 0, e;
  }
  evaluate(t, e) {
    let r, n, s, a;
    const o = new ut();
    let h, l, u, c, f, p, v, m;
    f = t.getModel().parameters.values, p = t.getModel().parameters.maximumValues, v = t.getModel().parameters.minimumValues, m = t.getModel().parameters.defaultValues;
    for (let d = 0; d < this._physicsRig.subRigCount; ++d) {
      r = { angle: 0 }, o.x = 0, o.y = 0, h = this._physicsRig.settings[d], l = this._physicsRig.inputs.slice(h.baseInputIndex), u = this._physicsRig.outputs.slice(h.baseOutputIndex), c = this._physicsRig.particles.slice(h.baseParticleIndex);
      for (let x = 0; x < h.inputCount; ++x)
        n = l[x].weight / dc, l[x].sourceParameterIndex == -1 && (l[x].sourceParameterIndex = t.getParameterIndex(l[x].source.id)), l[x].getNormalizedParameterValue(o, r, f[l[x].sourceParameterIndex], v[l[x].sourceParameterIndex], p[l[x].sourceParameterIndex], m[l[x].sourceParameterIndex], h.normalizationPosition, h.normalizationAngle, l[x].reflect, n);
      s = xt.degreesToRadian(-r.angle), o.x = o.x * xt.cos(s) - o.y * xt.sin(s), o.y = o.x * xt.sin(s) + o.y * xt.cos(s), Z0(c, h.particleCount, o, r.angle, this._options.wind, N0 * h.normalizationPosition.maximum, e, B0);
      for (let x = 0; x < h.outputCount; ++x) {
        const S = u[x].vertexIndex;
        if (S < 1 || S >= h.particleCount)
          break;
        u[x].destinationParameterIndex == -1 && (u[x].destinationParameterIndex = t.getParameterIndex(u[x].destination.id));
        const C = new ut();
        C.x = c[S].position.x - c[S - 1].position.x, C.y = c[S].position.y - c[S - 1].position.y, a = u[x].getValue(C, c, S, u[x].reflect, this._options.gravity);
        const D = u[x].destinationParameterIndex, y = !Float32Array.prototype.slice && "subarray" in Float32Array.prototype ? JSON.parse(JSON.stringify(f.subarray(D))) : f.slice(D);
        K0(y, v[D], p[D], a, u[x]);
        for (let b = D, g = 0; b < f.length; b++, g++)
          f[b] = y[g];
      }
    }
  }
  setOptions(t) {
    this._options = t;
  }
  getOption() {
    return this._options;
  }
  constructor() {
    this._options = new U0(), this._options.gravity.y = -1, this._options.gravity.x = 0, this._options.wind.x = 0, this._options.wind.y = 0;
  }
  release() {
    this._physicsRig = void 0;
  }
  parse(t) {
    this._physicsRig = new F0();
    let e = new L0(t);
    this._physicsRig.gravity = e.getGravity(), this._physicsRig.wind = e.getWind(), this._physicsRig.subRigCount = e.getSubRigCount();
    let r = 0, n = 0, s = 0;
    for (let a = 0; a < this._physicsRig.subRigCount; ++a) {
      const o = new R0();
      o.normalizationPosition.minimum = e.getNormalizationPositionMinimumValue(a), o.normalizationPosition.maximum = e.getNormalizationPositionMaximumValue(a), o.normalizationPosition.defalut = e.getNormalizationPositionDefaultValue(a), o.normalizationAngle.minimum = e.getNormalizationAngleMinimumValue(a), o.normalizationAngle.maximum = e.getNormalizationAngleMaximumValue(a), o.normalizationAngle.defalut = e.getNormalizationAngleDefaultValue(a), o.inputCount = e.getInputCount(a), o.baseInputIndex = r, r += o.inputCount;
      for (let h = 0; h < o.inputCount; ++h) {
        const l = new O0();
        switch (l.sourceParameterIndex = -1, l.weight = e.getInputWeight(a, h), l.reflect = e.getInputReflect(a, h), e.getInputType(a, h)) {
          case Wl:
            l.type = xr.CubismPhysicsSource_X, l.getNormalizedParameterValue = k0;
            break;
          case ql:
            l.type = xr.CubismPhysicsSource_Y, l.getNormalizedParameterValue = G0;
            break;
          case $l:
            l.type = xr.CubismPhysicsSource_Angle, l.getNormalizedParameterValue = X0;
            break;
        }
        l.source.targetType = eo.CubismPhysicsTargetType_Parameter, l.source.id = e.getInputSourceId(a, h), this._physicsRig.inputs.push(l);
      }
      o.outputCount = e.getOutputCount(a), o.baseOutputIndex = n, n += o.outputCount;
      for (let h = 0; h < o.outputCount; ++h) {
        const l = new D0();
        switch (l.destinationParameterIndex = -1, l.vertexIndex = e.getOutputVertexIndex(a, h), l.angleScale = e.getOutputAngleScale(a, h), l.weight = e.getOutputWeight(a, h), l.destination.targetType = eo.CubismPhysicsTargetType_Parameter, l.destination.id = e.getOutputDestinationId(a, h), e.getOutputType(a, h)) {
          case Wl:
            l.type = xr.CubismPhysicsSource_X, l.getValue = V0, l.getScale = W0;
            break;
          case ql:
            l.type = xr.CubismPhysicsSource_Y, l.getValue = H0, l.getScale = q0;
            break;
          case $l:
            l.type = xr.CubismPhysicsSource_Angle, l.getValue = j0, l.getScale = $0;
            break;
        }
        l.reflect = e.getOutputReflect(a, h), this._physicsRig.outputs.push(l);
      }
      o.particleCount = e.getParticleCount(a), o.baseParticleIndex = s, s += o.particleCount;
      for (let h = 0; h < o.particleCount; ++h) {
        const l = new I0();
        l.mobility = e.getParticleMobility(a, h), l.delay = e.getParticleDelay(a, h), l.acceleration = e.getParticleAcceleration(a, h), l.radius = e.getParticleRadius(a, h), l.position = e.getParticlePosition(a, h), this._physicsRig.particles.push(l);
      }
      this._physicsRig.settings.push(o);
    }
    this.initialize(), e.release();
  }
  initialize() {
    let t, e, r;
    for (let n = 0; n < this._physicsRig.subRigCount; ++n) {
      e = this._physicsRig.settings[n], t = this._physicsRig.particles.slice(e.baseParticleIndex), t[0].initialPosition = new ut(0, 0), t[0].lastPosition = new ut(t[0].initialPosition.x, t[0].initialPosition.y), t[0].lastGravity = new ut(0, -1), t[0].lastGravity.y *= -1, t[0].velocity = new ut(0, 0), t[0].force = new ut(0, 0);
      for (let s = 1; s < e.particleCount; ++s)
        r = new ut(0, 0), r.y = t[s].radius, t[s].initialPosition = new ut(t[s - 1].initialPosition.x + r.x, t[s - 1].initialPosition.y + r.y), t[s].position = new ut(t[s].initialPosition.x, t[s].initialPosition.y), t[s].lastPosition = new ut(t[s].initialPosition.x, t[s].initialPosition.y), t[s].lastGravity = new ut(0, -1), t[s].lastGravity.y *= -1, t[s].velocity = new ut(0, 0), t[s].force = new ut(0, 0);
    }
  }
}
class U0 {
  constructor() {
    this.gravity = new ut(0, 0), this.wind = new ut(0, 0);
  }
}
function k0(i, t, e, r, n, s, a, o, h, l) {
  i.x += wo(e, r, n, s, a.minimum, a.maximum, a.defalut, h) * l;
}
function G0(i, t, e, r, n, s, a, o, h, l) {
  i.y += wo(e, r, n, s, a.minimum, a.maximum, a.defalut, h) * l;
}
function X0(i, t, e, r, n, s, a, o, h, l) {
  t.angle += wo(e, r, n, s, o.minimum, o.maximum, o.defalut, h) * l;
}
function V0(i, t, e, r, n) {
  let s = i.x;
  return r && (s *= -1), s;
}
function H0(i, t, e, r, n) {
  let s = i.y;
  return r && (s *= -1), s;
}
function j0(i, t, e, r, n) {
  let s;
  return e >= 2 ? n = t[e - 1].position.substract(t[e - 2].position) : n = n.multiplyByScaler(-1), s = xt.directionToRadian(n, i), r && (s *= -1), s;
}
function z0(i, t) {
  return Math.abs(Math.max(i, t) - Math.min(i, t));
}
function Y0(i, t) {
  return Math.min(i, t) + z0(i, t) / 2;
}
function W0(i, t) {
  return i.x;
}
function q0(i, t) {
  return i.y;
}
function $0(i, t) {
  return t;
}
function Z0(i, t, e, r, n, s, a, o) {
  let h, l, u, c, f = new ut(0, 0), p = new ut(0, 0), v = new ut(0, 0), m = new ut(0, 0);
  i[0].position = new ut(e.x, e.y), h = xt.degreesToRadian(r), c = xt.radianToDirection(h), c.normalize();
  for (let d = 1; d < t; ++d)
    i[d].force = c.multiplyByScaler(i[d].acceleration).add(n), i[d].lastPosition = new ut(i[d].position.x, i[d].position.y), l = i[d].delay * a * 30, f = i[d].position.substract(i[d - 1].position), u = xt.directionToRadian(i[d].lastGravity, c) / o, f.x = xt.cos(u) * f.x - f.y * xt.sin(u), f.y = xt.sin(u) * f.x + f.y * xt.cos(u), i[d].position = i[d - 1].position.add(f), p = i[d].velocity.multiplyByScaler(l), v = i[d].force.multiplyByScaler(l).multiplyByScaler(l), i[d].position = i[d].position.add(p).add(v), m = i[d].position.substract(i[d - 1].position), m.normalize(), i[d].position = i[d - 1].position.add(m.multiplyByScaler(i[d].radius)), xt.abs(i[d].position.x) < s && (i[d].position.x = 0), l != 0 && (i[d].velocity = i[d].position.substract(i[d].lastPosition), i[d].velocity = i[d].velocity.divisionByScalar(l), i[d].velocity = i[d].velocity.multiplyByScaler(i[d].mobility)), i[d].force = new ut(0, 0), i[d].lastGravity = new ut(c.x, c.y);
}
function K0(i, t, e, r, n) {
  let s, a, o;
  s = n.getScale(n.translationScale, n.angleScale), a = r * s, a < t ? (a < n.valueBelowMinimum && (n.valueBelowMinimum = a), a = t) : a > e && (a > n.valueExceededMaximum && (n.valueExceededMaximum = a), a = e), o = n.weight / dc, o >= 1 || (a = i[0] * (1 - o) + a * o), i[0] = a;
}
function wo(i, t, e, r, n, s, a, o) {
  let h = 0;
  const l = xt.max(e, t);
  l < i && (i = l);
  const u = xt.min(e, t);
  u > i && (i = u);
  const c = xt.min(n, s), f = xt.max(n, s), p = a, v = Y0(u, l), m = i - v;
  switch (Math.sign(m)) {
    case 1: {
      const d = f - p, x = l - v;
      x != 0 && (h = m * (d / x), h += p);
      break;
    }
    case -1: {
      const d = c - p, x = u - v;
      x != 0 && (h = m * (d / x), h += p);
      break;
    }
    case 0: {
      h = p;
      break;
    }
  }
  return o ? h : h * -1;
}
class ro {
  constructor(t = 0, e = 0, r = 0, n = 0) {
    this.x = t, this.y = e, this.width = r, this.height = n;
  }
  getCenterX() {
    return this.x + 0.5 * this.width;
  }
  getCenterY() {
    return this.y + 0.5 * this.height;
  }
  getRight() {
    return this.x + this.width;
  }
  getBottom() {
    return this.y + this.height;
  }
  setRect(t) {
    this.x = t.x, this.y = t.y, this.width = t.width, this.height = t.height;
  }
  expand(t, e) {
    this.x -= t, this.y -= e, this.width += t * 2, this.height += e * 2;
  }
}
const ya = 4, J0 = 10;
let fr, fi, io;
class xa {
  getChannelFlagAsColor(t) {
    return this._channelColors[t];
  }
  getMaskRenderTexture() {
    let t = 0;
    if (this._maskTexture && this._maskTexture.texture != 0 && (this._maskTexture.frameNo = this._currentFrameNo, t = this._maskTexture.texture), t == 0) {
      const e = this._clippingMaskBufferSize;
      this._colorBuffer = this.gl.createTexture(), this.gl.bindTexture(this.gl.TEXTURE_2D, this._colorBuffer), this.gl.texImage2D(this.gl.TEXTURE_2D, 0, this.gl.RGBA, e, e, 0, this.gl.RGBA, this.gl.UNSIGNED_BYTE, null), this.gl.texParameteri(this.gl.TEXTURE_2D, this.gl.TEXTURE_WRAP_S, this.gl.CLAMP_TO_EDGE), this.gl.texParameteri(this.gl.TEXTURE_2D, this.gl.TEXTURE_WRAP_T, this.gl.CLAMP_TO_EDGE), this.gl.texParameteri(this.gl.TEXTURE_2D, this.gl.TEXTURE_MIN_FILTER, this.gl.LINEAR), this.gl.texParameteri(this.gl.TEXTURE_2D, this.gl.TEXTURE_MAG_FILTER, this.gl.LINEAR), this.gl.bindTexture(this.gl.TEXTURE_2D, null), t = this.gl.createFramebuffer(), this.gl.bindFramebuffer(this.gl.FRAMEBUFFER, t), this.gl.framebufferTexture2D(this.gl.FRAMEBUFFER, this.gl.COLOR_ATTACHMENT0, this.gl.TEXTURE_2D, this._colorBuffer, 0), this.gl.bindFramebuffer(this.gl.FRAMEBUFFER, io), this._maskTexture = new Q0(this._currentFrameNo, t);
    }
    return t;
  }
  setGL(t) {
    this.gl = t;
  }
  calcClippedDrawTotalBounds(t, e) {
    let r = Number.MAX_VALUE, n = Number.MAX_VALUE, s = Number.MIN_VALUE, a = Number.MIN_VALUE;
    const o = e._clippedDrawableIndexList.length;
    for (let h = 0; h < o; h++) {
      const l = e._clippedDrawableIndexList[h], u = t.getDrawableVertexCount(l), c = t.getDrawableVertices(l);
      let f = Number.MAX_VALUE, p = Number.MAX_VALUE, v = Number.MIN_VALUE, m = Number.MIN_VALUE;
      const d = u * ga.vertexStep;
      for (let x = ga.vertexOffset; x < d; x += ga.vertexStep) {
        const S = c[x], C = c[x + 1];
        S < f && (f = S), S > v && (v = S), C < p && (p = C), C > m && (m = C);
      }
      if (f != Number.MAX_VALUE)
        if (f < r && (r = f), p < n && (n = p), v > s && (s = v), m > a && (a = m), r == Number.MAX_VALUE)
          e._allClippedDrawRect.x = 0, e._allClippedDrawRect.y = 0, e._allClippedDrawRect.width = 0, e._allClippedDrawRect.height = 0, e._isUsing = !1;
        else {
          e._isUsing = !0;
          const x = s - r, S = a - n;
          e._allClippedDrawRect.x = r, e._allClippedDrawRect.y = n, e._allClippedDrawRect.width = x, e._allClippedDrawRect.height = S;
        }
    }
  }
  constructor() {
    this._maskRenderTexture = null, this._colorBuffer = null, this._currentFrameNo = 0, this._clippingMaskBufferSize = 256, this._clippingContextListForMask = [], this._clippingContextListForDraw = [], this._channelColors = [], this._tmpBoundsOnModel = new ro(), this._tmpMatrix = new oe(), this._tmpMatrixForMask = new oe(), this._tmpMatrixForDraw = new oe();
    let t = new ui();
    t.R = 1, t.G = 0, t.B = 0, t.A = 0, this._channelColors.push(t), t = new ui(), t.R = 0, t.G = 1, t.B = 0, t.A = 0, this._channelColors.push(t), t = new ui(), t.R = 0, t.G = 0, t.B = 1, t.A = 0, this._channelColors.push(t), t = new ui(), t.R = 0, t.G = 0, t.B = 0, t.A = 1, this._channelColors.push(t);
  }
  release() {
    var t, e, r;
    const n = this;
    for (let s = 0; s < this._clippingContextListForMask.length; s++)
      this._clippingContextListForMask[s] && ((t = this._clippingContextListForMask[s]) == null || t.release());
    n._clippingContextListForMask = void 0, n._clippingContextListForDraw = void 0, this._maskTexture && ((e = this.gl) == null || e.deleteFramebuffer(this._maskTexture.texture), n._maskTexture = void 0), n._channelColors = void 0, (r = this.gl) == null || r.deleteTexture(this._colorBuffer), this._colorBuffer = null;
  }
  initialize(t, e, r, n) {
    for (let s = 0; s < e; s++) {
      if (n[s] <= 0) {
        this._clippingContextListForDraw.push(null);
        continue;
      }
      let a = this.findSameClip(r[s], n[s]);
      a == null && (a = new tx(this, r[s], n[s]), this._clippingContextListForMask.push(a)), a.addClippedDrawable(s), this._clippingContextListForDraw.push(a);
    }
  }
  setupClippingContext(t, e) {
    this._currentFrameNo++;
    let r = 0;
    for (let n = 0; n < this._clippingContextListForMask.length; n++) {
      const s = this._clippingContextListForMask[n];
      this.calcClippedDrawTotalBounds(t, s), s._isUsing && r++;
    }
    if (r > 0) {
      this.gl.viewport(0, 0, this._clippingMaskBufferSize, this._clippingMaskBufferSize), this._maskRenderTexture = this.getMaskRenderTexture(), e.getMvpMatrix(), e.preDraw(), this.setupLayoutBounds(r), this.gl.bindFramebuffer(this.gl.FRAMEBUFFER, this._maskRenderTexture), this.gl.clearColor(1, 1, 1, 1), this.gl.clear(this.gl.COLOR_BUFFER_BIT);
      for (let n = 0; n < this._clippingContextListForMask.length; n++) {
        const s = this._clippingContextListForMask[n], a = s._allClippedDrawRect, o = s._layoutBounds, h = 0.05;
        this._tmpBoundsOnModel.setRect(a), this._tmpBoundsOnModel.expand(a.width * h, a.height * h);
        const l = o.width / this._tmpBoundsOnModel.width, u = o.height / this._tmpBoundsOnModel.height;
        this._tmpMatrix.loadIdentity(), this._tmpMatrix.translateRelative(-1, -1), this._tmpMatrix.scaleRelative(2, 2), this._tmpMatrix.translateRelative(o.x, o.y), this._tmpMatrix.scaleRelative(l, u), this._tmpMatrix.translateRelative(-this._tmpBoundsOnModel.x, -this._tmpBoundsOnModel.y), this._tmpMatrixForMask.setMatrix(this._tmpMatrix.getArray()), this._tmpMatrix.loadIdentity(), this._tmpMatrix.translateRelative(o.x, o.y), this._tmpMatrix.scaleRelative(l, u), this._tmpMatrix.translateRelative(-this._tmpBoundsOnModel.x, -this._tmpBoundsOnModel.y), this._tmpMatrixForDraw.setMatrix(this._tmpMatrix.getArray()), s._matrixForMask.setMatrix(this._tmpMatrixForMask.getArray()), s._matrixForDraw.setMatrix(this._tmpMatrixForDraw.getArray());
        const c = s._clippingIdCount;
        for (let f = 0; f < c; f++) {
          const p = s._clippingIdList[f];
          t.getDrawableDynamicFlagVertexPositionsDidChange(p) && (e.setIsCulling(t.getDrawableCulling(p) != !1), e.setClippingContextBufferForMask(s), e.drawMesh(t.getDrawableTextureIndices(p), t.getDrawableVertexIndexCount(p), t.getDrawableVertexCount(p), t.getDrawableVertexIndices(p), t.getDrawableVertices(p), t.getDrawableVertexUvs(p), t.getDrawableOpacity(p), Qe.CubismBlendMode_Normal, !1));
        }
      }
      this.gl.bindFramebuffer(this.gl.FRAMEBUFFER, io), e.setClippingContextBufferForMask(null), this.gl.viewport(fi[0], fi[1], fi[2], fi[3]);
    }
  }
  findSameClip(t, e) {
    for (let r = 0; r < this._clippingContextListForMask.length; r++) {
      const n = this._clippingContextListForMask[r], s = n._clippingIdCount;
      if (s != e)
        continue;
      let a = 0;
      for (let o = 0; o < s; o++) {
        const h = n._clippingIdList[o];
        for (let l = 0; l < s; l++)
          if (t[l] == h) {
            a++;
            break;
          }
      }
      if (a == s)
        return n;
    }
    return null;
  }
  setupLayoutBounds(t) {
    let e = t / ya, r = t % ya;
    e = ~~e, r = ~~r;
    let n = 0;
    for (let s = 0; s < ya; s++) {
      const a = e + (s < r ? 1 : 0);
      if (a != 0)
        if (a == 1) {
          const o = this._clippingContextListForMask[n++];
          o._layoutChannelNo = s, o._layoutBounds.x = 0, o._layoutBounds.y = 0, o._layoutBounds.width = 1, o._layoutBounds.height = 1;
        } else if (a == 2)
          for (let o = 0; o < a; o++) {
            let h = o % 2;
            h = ~~h;
            const l = this._clippingContextListForMask[n++];
            l._layoutChannelNo = s, l._layoutBounds.x = h * 0.5, l._layoutBounds.y = 0, l._layoutBounds.width = 0.5, l._layoutBounds.height = 1;
          }
        else if (a <= 4)
          for (let o = 0; o < a; o++) {
            let h = o % 2, l = o / 2;
            h = ~~h, l = ~~l;
            const u = this._clippingContextListForMask[n++];
            u._layoutChannelNo = s, u._layoutBounds.x = h * 0.5, u._layoutBounds.y = l * 0.5, u._layoutBounds.width = 0.5, u._layoutBounds.height = 0.5;
          }
        else if (a <= 9)
          for (let o = 0; o < a; o++) {
            let h = o % 3, l = o / 3;
            h = ~~h, l = ~~l;
            const u = this._clippingContextListForMask[n++];
            u._layoutChannelNo = s, u._layoutBounds.x = h / 3, u._layoutBounds.y = l / 3, u._layoutBounds.width = 1 / 3, u._layoutBounds.height = 1 / 3;
          }
        else if (Ei.supportMoreMaskDivisions && a <= 16)
          for (let o = 0; o < a; o++) {
            let h = o % 4, l = o / 4;
            h = ~~h, l = ~~l;
            const u = this._clippingContextListForMask[n++];
            u._layoutChannelNo = s, u._layoutBounds.x = h / 4, u._layoutBounds.y = l / 4, u._layoutBounds.width = 1 / 4, u._layoutBounds.height = 1 / 4;
          }
        else
          Gr("not supported mask count : {0}", a);
    }
  }
  getColorBuffer() {
    return this._colorBuffer;
  }
  getClippingContextListForDraw() {
    return this._clippingContextListForDraw;
  }
  setClippingMaskBufferSize(t) {
    this._clippingMaskBufferSize = t;
  }
  getClippingMaskBufferSize() {
    return this._clippingMaskBufferSize;
  }
}
class Q0 {
  constructor(t, e) {
    this.frameNo = t, this.texture = e;
  }
}
class tx {
  constructor(t, e, r) {
    this._isUsing = !1, this._owner = t, this._clippingIdList = e, this._clippingIdCount = r, this._allClippedDrawRect = new ro(), this._layoutBounds = new ro(), this._clippedDrawableIndexList = [], this._matrixForMask = new oe(), this._matrixForDraw = new oe();
  }
  release() {
    const t = this;
    t._layoutBounds = void 0, t._allClippedDrawRect = void 0, t._clippedDrawableIndexList = void 0;
  }
  addClippedDrawable(t) {
    this._clippedDrawableIndexList.push(t);
  }
  getClippingManager() {
    return this._owner;
  }
  setGl(t) {
    this._owner.setGL(t);
  }
}
class jr {
  static getInstance() {
    return fr == null && (fr = new jr()), fr;
  }
  static deleteInstance() {
    fr && (fr.release(), fr = void 0);
  }
  constructor() {
    this._shaderSets = [];
  }
  release() {
    this.releaseShaderProgram();
  }
  setupShaderProgram(t, e, r, n, s, a, o, h, l, u, c, f, p) {
    c || Gr("NoPremultipliedAlpha is not allowed"), this._shaderSets.length == 0 && this.generateShaders();
    let v, m, d, x;
    const S = t.getClippingContextBufferForMask();
    if (S != null) {
      const C = this._shaderSets[di.ShaderNames_SetupMask];
      this.gl.useProgram(C.shaderProgram), this.gl.activeTexture(this.gl.TEXTURE0), this.gl.bindTexture(this.gl.TEXTURE_2D, e), this.gl.uniform1i(C.samplerTexture0Location, 0), o.vertex == null && (o.vertex = this.gl.createBuffer()), this.gl.bindBuffer(this.gl.ARRAY_BUFFER, o.vertex), this.gl.bufferData(this.gl.ARRAY_BUFFER, n, this.gl.DYNAMIC_DRAW), this.gl.enableVertexAttribArray(C.attributePositionLocation), this.gl.vertexAttribPointer(C.attributePositionLocation, 2, this.gl.FLOAT, !1, 0, 0), o.uv == null && (o.uv = this.gl.createBuffer()), this.gl.bindBuffer(this.gl.ARRAY_BUFFER, o.uv), this.gl.bufferData(this.gl.ARRAY_BUFFER, a, this.gl.DYNAMIC_DRAW), this.gl.enableVertexAttribArray(C.attributeTexCoordLocation), this.gl.vertexAttribPointer(C.attributeTexCoordLocation, 2, this.gl.FLOAT, !1, 0, 0);
      const D = S._layoutChannelNo, y = S.getClippingManager().getChannelFlagAsColor(D);
      this.gl.uniform4f(C.uniformChannelFlagLocation, y.R, y.G, y.B, y.A), this.gl.uniformMatrix4fv(C.uniformClipMatrixLocation, !1, S._matrixForMask.getArray());
      const b = S._layoutBounds;
      this.gl.uniform4f(C.uniformBaseColorLocation, b.x * 2 - 1, b.y * 2 - 1, b.getRight() * 2 - 1, b.getBottom() * 2 - 1), v = this.gl.ZERO, m = this.gl.ONE_MINUS_SRC_COLOR, d = this.gl.ZERO, x = this.gl.ONE_MINUS_SRC_ALPHA;
    } else {
      const C = t.getClippingContextBufferForDraw(), y = C != null ? p ? 2 : 1 : 0;
      let b;
      switch (l) {
        case Qe.CubismBlendMode_Normal:
        default:
          b = this._shaderSets[di.ShaderNames_NormalPremultipliedAlpha + y], v = this.gl.ONE, m = this.gl.ONE_MINUS_SRC_ALPHA, d = this.gl.ONE, x = this.gl.ONE_MINUS_SRC_ALPHA;
          break;
        case Qe.CubismBlendMode_Additive:
          b = this._shaderSets[di.ShaderNames_AddPremultipliedAlpha + y], v = this.gl.ONE, m = this.gl.ONE, d = this.gl.ZERO, x = this.gl.ONE;
          break;
        case Qe.CubismBlendMode_Multiplicative:
          b = this._shaderSets[di.ShaderNames_MultPremultipliedAlpha + y], v = this.gl.DST_COLOR, m = this.gl.ONE_MINUS_SRC_ALPHA, d = this.gl.ZERO, x = this.gl.ONE;
          break;
      }
      if (this.gl.useProgram(b.shaderProgram), o.vertex == null && (o.vertex = this.gl.createBuffer()), this.gl.bindBuffer(this.gl.ARRAY_BUFFER, o.vertex), this.gl.bufferData(this.gl.ARRAY_BUFFER, n, this.gl.DYNAMIC_DRAW), this.gl.enableVertexAttribArray(b.attributePositionLocation), this.gl.vertexAttribPointer(b.attributePositionLocation, 2, this.gl.FLOAT, !1, 0, 0), o.uv == null && (o.uv = this.gl.createBuffer()), this.gl.bindBuffer(this.gl.ARRAY_BUFFER, o.uv), this.gl.bufferData(this.gl.ARRAY_BUFFER, a, this.gl.DYNAMIC_DRAW), this.gl.enableVertexAttribArray(b.attributeTexCoordLocation), this.gl.vertexAttribPointer(b.attributeTexCoordLocation, 2, this.gl.FLOAT, !1, 0, 0), C != null) {
        this.gl.activeTexture(this.gl.TEXTURE1);
        const g = C.getClippingManager().getColorBuffer();
        this.gl.bindTexture(this.gl.TEXTURE_2D, g), this.gl.uniform1i(b.samplerTexture1Location, 1), this.gl.uniformMatrix4fv(b.uniformClipMatrixLocation, !1, C._matrixForDraw.getArray());
        const B = C._layoutChannelNo, R = C.getClippingManager().getChannelFlagAsColor(B);
        this.gl.uniform4f(b.uniformChannelFlagLocation, R.R, R.G, R.B, R.A);
      }
      this.gl.activeTexture(this.gl.TEXTURE0), this.gl.bindTexture(this.gl.TEXTURE_2D, e), this.gl.uniform1i(b.samplerTexture0Location, 0), this.gl.uniformMatrix4fv(b.uniformMatrixLocation, !1, f.getArray()), this.gl.uniform4f(b.uniformBaseColorLocation, u.R, u.G, u.B, u.A);
    }
    o.index == null && (o.index = this.gl.createBuffer()), this.gl.bindBuffer(this.gl.ELEMENT_ARRAY_BUFFER, o.index), this.gl.bufferData(this.gl.ELEMENT_ARRAY_BUFFER, s, this.gl.DYNAMIC_DRAW), this.gl.blendFuncSeparate(v, m, d, x);
  }
  releaseShaderProgram() {
    for (let t = 0; t < this._shaderSets.length; t++)
      this.gl.deleteProgram(this._shaderSets[t].shaderProgram), this._shaderSets[t].shaderProgram = 0;
    this._shaderSets = [];
  }
  generateShaders() {
    for (let t = 0; t < J0; t++)
      this._shaderSets.push({});
    this._shaderSets[0].shaderProgram = this.loadShaderProgram(ex, rx), this._shaderSets[1].shaderProgram = this.loadShaderProgram(ix, nx), this._shaderSets[2].shaderProgram = this.loadShaderProgram(Zl, sx), this._shaderSets[3].shaderProgram = this.loadShaderProgram(Zl, ax), this._shaderSets[4].shaderProgram = this._shaderSets[1].shaderProgram, this._shaderSets[5].shaderProgram = this._shaderSets[2].shaderProgram, this._shaderSets[6].shaderProgram = this._shaderSets[3].shaderProgram, this._shaderSets[7].shaderProgram = this._shaderSets[1].shaderProgram, this._shaderSets[8].shaderProgram = this._shaderSets[2].shaderProgram, this._shaderSets[9].shaderProgram = this._shaderSets[3].shaderProgram, this._shaderSets[0].attributePositionLocation = this.gl.getAttribLocation(this._shaderSets[0].shaderProgram, "a_position"), this._shaderSets[0].attributeTexCoordLocation = this.gl.getAttribLocation(this._shaderSets[0].shaderProgram, "a_texCoord"), this._shaderSets[0].samplerTexture0Location = this.gl.getUniformLocation(this._shaderSets[0].shaderProgram, "s_texture0"), this._shaderSets[0].uniformClipMatrixLocation = this.gl.getUniformLocation(this._shaderSets[0].shaderProgram, "u_clipMatrix"), this._shaderSets[0].uniformChannelFlagLocation = this.gl.getUniformLocation(this._shaderSets[0].shaderProgram, "u_channelFlag"), this._shaderSets[0].uniformBaseColorLocation = this.gl.getUniformLocation(this._shaderSets[0].shaderProgram, "u_baseColor"), this._shaderSets[1].attributePositionLocation = this.gl.getAttribLocation(this._shaderSets[1].shaderProgram, "a_position"), this._shaderSets[1].attributeTexCoordLocation = this.gl.getAttribLocation(this._shaderSets[1].shaderProgram, "a_texCoord"), this._shaderSets[1].samplerTexture0Location = this.gl.getUniformLocation(this._shaderSets[1].shaderProgram, "s_texture0"), this._shaderSets[1].uniformMatrixLocation = this.gl.getUniformLocation(this._shaderSets[1].shaderProgram, "u_matrix"), this._shaderSets[1].uniformBaseColorLocation = this.gl.getUniformLocation(this._shaderSets[1].shaderProgram, "u_baseColor"), this._shaderSets[2].attributePositionLocation = this.gl.getAttribLocation(this._shaderSets[2].shaderProgram, "a_position"), this._shaderSets[2].attributeTexCoordLocation = this.gl.getAttribLocation(this._shaderSets[2].shaderProgram, "a_texCoord"), this._shaderSets[2].samplerTexture0Location = this.gl.getUniformLocation(this._shaderSets[2].shaderProgram, "s_texture0"), this._shaderSets[2].samplerTexture1Location = this.gl.getUniformLocation(this._shaderSets[2].shaderProgram, "s_texture1"), this._shaderSets[2].uniformMatrixLocation = this.gl.getUniformLocation(this._shaderSets[2].shaderProgram, "u_matrix"), this._shaderSets[2].uniformClipMatrixLocation = this.gl.getUniformLocation(this._shaderSets[2].shaderProgram, "u_clipMatrix"), this._shaderSets[2].uniformChannelFlagLocation = this.gl.getUniformLocation(this._shaderSets[2].shaderProgram, "u_channelFlag"), this._shaderSets[2].uniformBaseColorLocation = this.gl.getUniformLocation(this._shaderSets[2].shaderProgram, "u_baseColor"), this._shaderSets[3].attributePositionLocation = this.gl.getAttribLocation(this._shaderSets[3].shaderProgram, "a_position"), this._shaderSets[3].attributeTexCoordLocation = this.gl.getAttribLocation(this._shaderSets[3].shaderProgram, "a_texCoord"), this._shaderSets[3].samplerTexture0Location = this.gl.getUniformLocation(this._shaderSets[3].shaderProgram, "s_texture0"), this._shaderSets[3].samplerTexture1Location = this.gl.getUniformLocation(this._shaderSets[3].shaderProgram, "s_texture1"), this._shaderSets[3].uniformMatrixLocation = this.gl.getUniformLocation(this._shaderSets[3].shaderProgram, "u_matrix"), this._shaderSets[3].uniformClipMatrixLocation = this.gl.getUniformLocation(this._shaderSets[3].shaderProgram, "u_clipMatrix"), this._shaderSets[3].uniformChannelFlagLocation = this.gl.getUniformLocation(this._shaderSets[3].shaderProgram, "u_channelFlag"), this._shaderSets[3].uniformBaseColorLocation = this.gl.getUniformLocation(this._shaderSets[3].shaderProgram, "u_baseColor"), this._shaderSets[4].attributePositionLocation = this.gl.getAttribLocation(this._shaderSets[4].shaderProgram, "a_position"), this._shaderSets[4].attributeTexCoordLocation = this.gl.getAttribLocation(this._shaderSets[4].shaderProgram, "a_texCoord"), this._shaderSets[4].samplerTexture0Location = this.gl.getUniformLocation(this._shaderSets[4].shaderProgram, "s_texture0"), this._shaderSets[4].uniformMatrixLocation = this.gl.getUniformLocation(this._shaderSets[4].shaderProgram, "u_matrix"), this._shaderSets[4].uniformBaseColorLocation = this.gl.getUniformLocation(this._shaderSets[4].shaderProgram, "u_baseColor"), this._shaderSets[5].attributePositionLocation = this.gl.getAttribLocation(this._shaderSets[5].shaderProgram, "a_position"), this._shaderSets[5].attributeTexCoordLocation = this.gl.getAttribLocation(this._shaderSets[5].shaderProgram, "a_texCoord"), this._shaderSets[5].samplerTexture0Location = this.gl.getUniformLocation(this._shaderSets[5].shaderProgram, "s_texture0"), this._shaderSets[5].samplerTexture1Location = this.gl.getUniformLocation(this._shaderSets[5].shaderProgram, "s_texture1"), this._shaderSets[5].uniformMatrixLocation = this.gl.getUniformLocation(this._shaderSets[5].shaderProgram, "u_matrix"), this._shaderSets[5].uniformClipMatrixLocation = this.gl.getUniformLocation(this._shaderSets[5].shaderProgram, "u_clipMatrix"), this._shaderSets[5].uniformChannelFlagLocation = this.gl.getUniformLocation(this._shaderSets[5].shaderProgram, "u_channelFlag"), this._shaderSets[5].uniformBaseColorLocation = this.gl.getUniformLocation(this._shaderSets[5].shaderProgram, "u_baseColor"), this._shaderSets[6].attributePositionLocation = this.gl.getAttribLocation(this._shaderSets[6].shaderProgram, "a_position"), this._shaderSets[6].attributeTexCoordLocation = this.gl.getAttribLocation(this._shaderSets[6].shaderProgram, "a_texCoord"), this._shaderSets[6].samplerTexture0Location = this.gl.getUniformLocation(this._shaderSets[6].shaderProgram, "s_texture0"), this._shaderSets[6].samplerTexture1Location = this.gl.getUniformLocation(this._shaderSets[6].shaderProgram, "s_texture1"), this._shaderSets[6].uniformMatrixLocation = this.gl.getUniformLocation(this._shaderSets[6].shaderProgram, "u_matrix"), this._shaderSets[6].uniformClipMatrixLocation = this.gl.getUniformLocation(this._shaderSets[6].shaderProgram, "u_clipMatrix"), this._shaderSets[6].uniformChannelFlagLocation = this.gl.getUniformLocation(this._shaderSets[6].shaderProgram, "u_channelFlag"), this._shaderSets[6].uniformBaseColorLocation = this.gl.getUniformLocation(this._shaderSets[6].shaderProgram, "u_baseColor"), this._shaderSets[7].attributePositionLocation = this.gl.getAttribLocation(this._shaderSets[7].shaderProgram, "a_position"), this._shaderSets[7].attributeTexCoordLocation = this.gl.getAttribLocation(this._shaderSets[7].shaderProgram, "a_texCoord"), this._shaderSets[7].samplerTexture0Location = this.gl.getUniformLocation(this._shaderSets[7].shaderProgram, "s_texture0"), this._shaderSets[7].uniformMatrixLocation = this.gl.getUniformLocation(this._shaderSets[7].shaderProgram, "u_matrix"), this._shaderSets[7].uniformBaseColorLocation = this.gl.getUniformLocation(this._shaderSets[7].shaderProgram, "u_baseColor"), this._shaderSets[8].attributePositionLocation = this.gl.getAttribLocation(this._shaderSets[8].shaderProgram, "a_position"), this._shaderSets[8].attributeTexCoordLocation = this.gl.getAttribLocation(this._shaderSets[8].shaderProgram, "a_texCoord"), this._shaderSets[8].samplerTexture0Location = this.gl.getUniformLocation(this._shaderSets[8].shaderProgram, "s_texture0"), this._shaderSets[8].samplerTexture1Location = this.gl.getUniformLocation(this._shaderSets[8].shaderProgram, "s_texture1"), this._shaderSets[8].uniformMatrixLocation = this.gl.getUniformLocation(this._shaderSets[8].shaderProgram, "u_matrix"), this._shaderSets[8].uniformClipMatrixLocation = this.gl.getUniformLocation(this._shaderSets[8].shaderProgram, "u_clipMatrix"), this._shaderSets[8].uniformChannelFlagLocation = this.gl.getUniformLocation(this._shaderSets[8].shaderProgram, "u_channelFlag"), this._shaderSets[8].uniformBaseColorLocation = this.gl.getUniformLocation(this._shaderSets[8].shaderProgram, "u_baseColor"), this._shaderSets[9].attributePositionLocation = this.gl.getAttribLocation(this._shaderSets[9].shaderProgram, "a_position"), this._shaderSets[9].attributeTexCoordLocation = this.gl.getAttribLocation(this._shaderSets[9].shaderProgram, "a_texCoord"), this._shaderSets[9].samplerTexture0Location = this.gl.getUniformLocation(this._shaderSets[9].shaderProgram, "s_texture0"), this._shaderSets[9].samplerTexture1Location = this.gl.getUniformLocation(this._shaderSets[9].shaderProgram, "s_texture1"), this._shaderSets[9].uniformMatrixLocation = this.gl.getUniformLocation(this._shaderSets[9].shaderProgram, "u_matrix"), this._shaderSets[9].uniformClipMatrixLocation = this.gl.getUniformLocation(this._shaderSets[9].shaderProgram, "u_clipMatrix"), this._shaderSets[9].uniformChannelFlagLocation = this.gl.getUniformLocation(this._shaderSets[9].shaderProgram, "u_channelFlag"), this._shaderSets[9].uniformBaseColorLocation = this.gl.getUniformLocation(this._shaderSets[9].shaderProgram, "u_baseColor");
  }
  loadShaderProgram(t, e) {
    let r = this.gl.createProgram(), n = this.compileShaderSource(this.gl.VERTEX_SHADER, t);
    if (!n)
      return Gr("Vertex shader compile error!"), 0;
    let s = this.compileShaderSource(this.gl.FRAGMENT_SHADER, e);
    return s ? (this.gl.attachShader(r, n), this.gl.attachShader(r, s), this.gl.linkProgram(r), this.gl.getProgramParameter(r, this.gl.LINK_STATUS) ? (this.gl.deleteShader(n), this.gl.deleteShader(s), r) : (Gr("Failed to link program: {0}", r), this.gl.deleteShader(n), this.gl.deleteShader(s), r && this.gl.deleteProgram(r), 0)) : (Gr("Vertex shader compile error!"), 0);
  }
  compileShaderSource(t, e) {
    const r = e, n = this.gl.createShader(t);
    if (this.gl.shaderSource(n, r), this.gl.compileShader(n), !n) {
      const a = this.gl.getShaderInfoLog(n);
      Gr("Shader compile log: {0} ", a);
    }
    return this.gl.getShaderParameter(n, this.gl.COMPILE_STATUS) ? n : (this.gl.deleteShader(n), null);
  }
  setGl(t) {
    this.gl = t;
  }
}
var di = /* @__PURE__ */ ((i) => (i[i.ShaderNames_SetupMask = 0] = "ShaderNames_SetupMask", i[i.ShaderNames_NormalPremultipliedAlpha = 1] = "ShaderNames_NormalPremultipliedAlpha", i[i.ShaderNames_NormalMaskedPremultipliedAlpha = 2] = "ShaderNames_NormalMaskedPremultipliedAlpha", i[i.ShaderNames_NomralMaskedInvertedPremultipliedAlpha = 3] = "ShaderNames_NomralMaskedInvertedPremultipliedAlpha", i[i.ShaderNames_AddPremultipliedAlpha = 4] = "ShaderNames_AddPremultipliedAlpha", i[i.ShaderNames_AddMaskedPremultipliedAlpha = 5] = "ShaderNames_AddMaskedPremultipliedAlpha", i[i.ShaderNames_AddMaskedPremultipliedAlphaInverted = 6] = "ShaderNames_AddMaskedPremultipliedAlphaInverted", i[i.ShaderNames_MultPremultipliedAlpha = 7] = "ShaderNames_MultPremultipliedAlpha", i[i.ShaderNames_MultMaskedPremultipliedAlpha = 8] = "ShaderNames_MultMaskedPremultipliedAlpha", i[i.ShaderNames_MultMaskedPremultipliedAlphaInverted = 9] = "ShaderNames_MultMaskedPremultipliedAlphaInverted", i))(di || {});
const ex = "attribute vec4     a_position;attribute vec2     a_texCoord;varying vec2       v_texCoord;varying vec4       v_myPos;uniform mat4       u_clipMatrix;void main(){   gl_Position = u_clipMatrix * a_position;   v_myPos = u_clipMatrix * a_position;   v_texCoord = a_texCoord;   v_texCoord.y = 1.0 - v_texCoord.y;}", rx = "precision mediump float;varying vec2       v_texCoord;varying vec4       v_myPos;uniform vec4       u_baseColor;uniform vec4       u_channelFlag;uniform sampler2D  s_texture0;void main(){   float isInside =        step(u_baseColor.x, v_myPos.x/v_myPos.w)       * step(u_baseColor.y, v_myPos.y/v_myPos.w)       * step(v_myPos.x/v_myPos.w, u_baseColor.z)       * step(v_myPos.y/v_myPos.w, u_baseColor.w);   gl_FragColor = u_channelFlag * texture2D(s_texture0, v_texCoord).a * isInside;}", ix = "attribute vec4     a_position;attribute vec2     a_texCoord;varying vec2       v_texCoord;uniform mat4       u_matrix;void main(){   gl_Position = u_matrix * a_position;   v_texCoord = a_texCoord;   v_texCoord.y = 1.0 - v_texCoord.y;}", Zl = "attribute vec4     a_position;attribute vec2     a_texCoord;varying vec2       v_texCoord;varying vec4       v_clipPos;uniform mat4       u_matrix;uniform mat4       u_clipMatrix;void main(){   gl_Position = u_matrix * a_position;   v_clipPos = u_clipMatrix * a_position;   v_texCoord = a_texCoord;   v_texCoord.y = 1.0 - v_texCoord.y;}", nx = "precision mediump float;varying vec2       v_texCoord;uniform vec4       u_baseColor;uniform sampler2D  s_texture0;void main(){   gl_FragColor = texture2D(s_texture0 , v_texCoord) * u_baseColor;}", sx = "precision mediump float;varying vec2       v_texCoord;varying vec4       v_clipPos;uniform vec4       u_baseColor;uniform vec4       u_channelFlag;uniform sampler2D  s_texture0;uniform sampler2D  s_texture1;void main(){   vec4 col_formask = texture2D(s_texture0 , v_texCoord) * u_baseColor;   vec4 clipMask = (1.0 - texture2D(s_texture1, v_clipPos.xy / v_clipPos.w)) * u_channelFlag;   float maskVal = clipMask.r + clipMask.g + clipMask.b + clipMask.a;   col_formask = col_formask * maskVal;   gl_FragColor = col_formask;}", ax = "precision mediump float;varying vec2 v_texCoord;varying vec4 v_clipPos;uniform sampler2D s_texture0;uniform sampler2D s_texture1;uniform vec4 u_channelFlag;uniform vec4 u_baseColor;void main(){vec4 col_formask = texture2D(s_texture0, v_texCoord) * u_baseColor;vec4 clipMask = (1.0 - texture2D(s_texture1, v_clipPos.xy / v_clipPos.w)) * u_channelFlag;float maskVal = clipMask.r + clipMask.g + clipMask.b + clipMask.a;col_formask = col_formask * (1.0 - maskVal);gl_FragColor = col_formask;}";
class pc extends yo {
  constructor() {
    super(), this._clippingContextBufferForMask = null, this._clippingContextBufferForDraw = null, this._clippingManager = new xa(), this.firstDraw = !0, this._textures = {}, this._sortedDrawableIndexList = [], this._bufferData = {
      vertex: null,
      uv: null,
      index: null
    };
  }
  initialize(t) {
    t.isUsingMasking() && (this._clippingManager = new xa(), this._clippingManager.initialize(t, t.getDrawableCount(), t.getDrawableMasks(), t.getDrawableMaskCounts()));
    for (let e = t.getDrawableCount() - 1; e >= 0; e--)
      this._sortedDrawableIndexList[e] = 0;
    super.initialize(t);
  }
  bindTexture(t, e) {
    this._textures[t] = e;
  }
  getBindedTextures() {
    return this._textures;
  }
  setClippingMaskBufferSize(t) {
    this._clippingManager.release(), this._clippingManager = new xa(), this._clippingManager.setClippingMaskBufferSize(t), this._clippingManager.initialize(this.getModel(), this.getModel().getDrawableCount(), this.getModel().getDrawableMasks(), this.getModel().getDrawableMaskCounts());
  }
  getClippingMaskBufferSize() {
    return this._clippingManager.getClippingMaskBufferSize();
  }
  release() {
    var t, e, r;
    const n = this;
    this._clippingManager.release(), n._clippingManager = void 0, (t = this.gl) == null || t.deleteBuffer(this._bufferData.vertex), this._bufferData.vertex = null, (e = this.gl) == null || e.deleteBuffer(this._bufferData.uv), this._bufferData.uv = null, (r = this.gl) == null || r.deleteBuffer(this._bufferData.index), this._bufferData.index = null, n._bufferData = void 0, n._textures = void 0;
  }
  doDrawModel() {
    this.preDraw(), this._clippingManager != null && this._clippingManager.setupClippingContext(this.getModel(), this);
    const t = this.getModel().getDrawableCount(), e = this.getModel().getDrawableRenderOrders();
    for (let r = 0; r < t; ++r) {
      const n = e[r];
      this._sortedDrawableIndexList[n] = r;
    }
    for (let r = 0; r < t; ++r) {
      const n = this._sortedDrawableIndexList[r];
      this.getModel().getDrawableDynamicFlagIsVisible(n) && (this.setClippingContextBufferForDraw(this._clippingManager != null ? this._clippingManager.getClippingContextListForDraw()[n] : null), this.setIsCulling(this.getModel().getDrawableCulling(n)), this.drawMesh(this.getModel().getDrawableTextureIndices(n), this.getModel().getDrawableVertexIndexCount(n), this.getModel().getDrawableVertexCount(n), this.getModel().getDrawableVertexIndices(n), this.getModel().getDrawableVertices(n), this.getModel().getDrawableVertexUvs(n), this.getModel().getDrawableOpacity(n), this.getModel().getDrawableBlendMode(n), this.getModel().getDrawableInvertedMaskBit(n)));
    }
  }
  drawMesh(t, e, r, n, s, a, o, h, l) {
    this.isCulling() ? this.gl.enable(this.gl.CULL_FACE) : this.gl.disable(this.gl.CULL_FACE), this.gl.frontFace(this.gl.CCW);
    const u = this.getModelColor();
    this.getClippingContextBufferForMask() == null && (u.A *= o, this.isPremultipliedAlpha() && (u.R *= u.A, u.G *= u.A, u.B *= u.A));
    let c = null;
    this._textures[t] != null && (c = this._textures[t]), jr.getInstance().setupShaderProgram(this, c, r, s, n, a, this._bufferData, o, h, u, this.isPremultipliedAlpha(), this.getMvpMatrix(), l), this.gl.drawElements(this.gl.TRIANGLES, e, this.gl.UNSIGNED_SHORT, 0), this.gl.useProgram(null), this.setClippingContextBufferForDraw(null), this.setClippingContextBufferForMask(null);
  }
  static doStaticRelease() {
    jr.deleteInstance();
  }
  setRenderState(t, e) {
    io = t, fi = e;
  }
  preDraw() {
    this.firstDraw && (this.firstDraw = !1, this._anisortopy = this.gl.getExtension("EXT_texture_filter_anisotropic") || this.gl.getExtension("WEBKIT_EXT_texture_filter_anisotropic") || this.gl.getExtension("MOZ_EXT_texture_filter_anisotropic")), this.gl.disable(this.gl.SCISSOR_TEST), this.gl.disable(this.gl.STENCIL_TEST), this.gl.disable(this.gl.DEPTH_TEST), this.gl.frontFace(this.gl.CW), this.gl.enable(this.gl.BLEND), this.gl.colorMask(!0, !0, !0, !0), this.gl.bindBuffer(this.gl.ARRAY_BUFFER, null), this.gl.bindBuffer(this.gl.ELEMENT_ARRAY_BUFFER, null);
  }
  setClippingContextBufferForMask(t) {
    this._clippingContextBufferForMask = t;
  }
  getClippingContextBufferForMask() {
    return this._clippingContextBufferForMask;
  }
  setClippingContextBufferForDraw(t) {
    this._clippingContextBufferForDraw = t;
  }
  getClippingContextBufferForDraw() {
    return this._clippingContextBufferForDraw;
  }
  startUp(t) {
    this.gl = t, this._clippingManager.setGL(t), jr.getInstance().setGl(t);
  }
}
yo.staticRelease = () => {
  pc.doStaticRelease();
};
class vc {
  constructor(t) {
    this.groups = t.Groups, this.hitAreas = t.HitAreas, this.layout = t.Layout, this.moc = t.FileReferences.Moc, this.expressions = t.FileReferences.Expressions, this.motions = t.FileReferences.Motions, this.textures = t.FileReferences.Textures, this.physics = t.FileReferences.Physics, this.pose = t.FileReferences.Pose;
  }
  getEyeBlinkParameters() {
    var t, e;
    return (e = (t = this.groups) == null ? void 0 : t.find((r) => r.Name === "EyeBlink")) == null ? void 0 : e.Ids;
  }
  getLipSyncParameters() {
    var t, e;
    return (e = (t = this.groups) == null ? void 0 : t.find((r) => r.Name === "LipSync")) == null ? void 0 : e.Ids;
  }
}
const ox = "ParamAngleX", hx = "ParamAngleY", lx = "ParamAngleZ", ux = "ParamEyeBallX", cx = "ParamEyeBallY", fx = "ParamBodyAngleX", dx = "ParamBreath", Kl = 2, Jl = 2;
var Qt;
((i) => {
  i.LOG_LEVEL_VERBOSE = 0, i.LOG_LEVEL_WARNING = 1, i.LOG_LEVEL_ERROR = 2, i.LOG_LEVEL_NONE = 999, i.logLevel = i.LOG_LEVEL_WARNING, i.sound = !0, i.motionSync = !0, i.motionFadingDuration = 500, i.idleMotionFadingDuration = 2e3, i.expressionFadingDuration = 500, i.preserveExpressionOnMotion = !0, i.cubism4 = Ei;
})(Qt || (Qt = {}));
const yt = {
  log(i, ...t) {
    Qt.logLevel <= Qt.LOG_LEVEL_VERBOSE && console.log(`[${i}]`, ...t);
  },
  warn(i, ...t) {
    Qt.logLevel <= Qt.LOG_LEVEL_WARNING && console.warn(`[${i}]`, ...t);
  },
  error(i, ...t) {
    Qt.logLevel <= Qt.LOG_LEVEL_ERROR && console.error(`[${i}]`, ...t);
  }
};
function Ql(i, t, e) {
  return i < t ? t : i > e ? e : i;
}
function mc(i, t) {
  t.forEach((e) => {
    Object.getOwnPropertyNames(e.prototype).forEach((r) => {
      r !== "constructor" && Object.defineProperty(i.prototype, r, Object.getOwnPropertyDescriptor(e.prototype, r));
    });
  });
}
function px(i) {
  let t = i.lastIndexOf("/");
  return t != -1 && (i = i.slice(0, t)), t = i.lastIndexOf("/"), t !== -1 && (i = i.slice(t + 1)), i;
}
function vx(i, t) {
  const e = i.indexOf(t);
  e !== -1 && i.splice(e, 1);
}
class gc extends ir {
  constructor(t, e) {
    super(), this.expressions = [], this.reserveExpressionIndex = -1, this.destroyed = !1, this.settings = t, this.tag = `ExpressionManager(${t.name})`;
  }
  init() {
    this.defaultExpression = this.createExpression({}, void 0), this.currentExpression = this.defaultExpression, this.stopAllExpressions();
  }
  loadExpression(t) {
    return Mt(this, null, function* () {
      if (!this.definitions[t]) {
        yt.warn(this.tag, `Undefined expression at [${t}]`);
        return;
      }
      if (this.expressions[t] === null) {
        yt.warn(this.tag, `Cannot set expression at [${t}] because it's already failed in loading.`);
        return;
      }
      if (this.expressions[t])
        return this.expressions[t];
      const e = yield this._loadExpression(t);
      return this.expressions[t] = e, e;
    });
  }
  _loadExpression(t) {
    throw new Error("Not implemented.");
  }
  setRandomExpression() {
    return Mt(this, null, function* () {
      if (this.definitions.length) {
        const t = [];
        for (let e = 0; e < this.definitions.length; e++)
          this.expressions[e] !== null && this.expressions[e] !== this.currentExpression && e !== this.reserveExpressionIndex && t.push(e);
        if (t.length) {
          const e = Math.floor(Math.random() * t.length);
          return this.setExpression(e);
        }
      }
      return !1;
    });
  }
  resetExpression() {
    this._setExpression(this.defaultExpression);
  }
  restoreExpression() {
    this._setExpression(this.currentExpression);
  }
  setExpression(t) {
    return Mt(this, null, function* () {
      if (typeof t != "number" && (t = this.getExpressionIndex(t)), !(t > -1 && t < this.definitions.length) || t === this.expressions.indexOf(this.currentExpression))
        return !1;
      this.reserveExpressionIndex = t;
      const e = yield this.loadExpression(t);
      return !e || this.reserveExpressionIndex !== t ? !1 : (this.reserveExpressionIndex = -1, this.currentExpression = e, this._setExpression(e), !0);
    });
  }
  update(t, e) {
    return this.isFinished() ? !1 : this.updateParameters(t, e);
  }
  destroy() {
    this.destroyed = !0, this.emit("destroy");
    const t = this;
    t.definitions = void 0, t.expressions = void 0;
  }
}
const tu = 0.01, mx = 40 / 7.5, gx = 1 / (0.15 * 1e3);
class _x {
  constructor() {
    this.targetX = 0, this.targetY = 0, this.x = 0, this.y = 0, this.vx = 0, this.vy = 0;
  }
  focus(t, e, r = !1) {
    this.targetX = Ql(t, -1, 1), this.targetY = Ql(e, -1, 1), r && (this.x = this.targetX, this.y = this.targetY);
  }
  update(t) {
    const e = this.targetX - this.x, r = this.targetY - this.y;
    if (Math.abs(e) < tu && Math.abs(r) < tu)
      return;
    const n = Math.sqrt(cr(e, 2) + cr(r, 2)), s = mx / (1e3 / t);
    let a = s * (e / n) - this.vx, o = s * (r / n) - this.vy;
    const h = Math.sqrt(cr(a, 2) + cr(o, 2)), l = s * gx * t;
    h > l && (a *= l / h, o *= l / h), this.vx += a, this.vy += o;
    const u = Math.sqrt(cr(this.vx, 2) + cr(this.vy, 2)), c = 0.5 * (Math.sqrt(cr(l, 2) + 8 * l * n) - l);
    u > c && (this.vx *= c / u, this.vy *= c / u), this.x += this.vx, this.y += this.vy;
  }
}
class Po {
  constructor(t) {
    this.json = t;
    let e = t.url;
    if (typeof e != "string")
      throw new TypeError("The `url` field in settings JSON must be defined as a string.");
    this.url = e, this.name = px(this.url);
  }
  resolveURL(t) {
    return He.resolve(this.url, t);
  }
  replaceFiles(t) {
    this.moc = t(this.moc, "moc"), this.pose !== void 0 && (this.pose = t(this.pose, "pose")), this.physics !== void 0 && (this.physics = t(this.physics, "physics"));
    for (let e = 0; e < this.textures.length; e++)
      this.textures[e] = t(this.textures[e], `textures[${e}]`);
  }
  getDefinedFiles() {
    const t = [];
    return this.replaceFiles((e) => (t.push(e), e)), t;
  }
  validateFiles(t) {
    const e = (s, a) => {
      const o = this.resolveURL(s);
      if (!t.includes(o)) {
        if (a)
          throw new Error(`File "${s}" is defined in settings, but doesn't exist in given files`);
        return !1;
      }
      return !0;
    };
    return [this.moc, ...this.textures].forEach((s) => e(s, !0)), this.getDefinedFiles().filter((s) => e(s, !1));
  }
}
var no = /* @__PURE__ */ ((i) => (i[i.NONE = 0] = "NONE", i[i.IDLE = 1] = "IDLE", i[i.NORMAL = 2] = "NORMAL", i[i.FORCE = 3] = "FORCE", i))(no || {});
class yx {
  constructor() {
    this.debug = !1, this.currentPriority = 0, this.reservePriority = 0;
  }
  reserve(t, e, r) {
    if (r <= 0)
      return yt.log(this.tag, "Cannot start a motion with MotionPriority.NONE."), !1;
    if (t === this.currentGroup && e === this.currentIndex)
      return yt.log(this.tag, "Motion is already playing.", this.dump(t, e)), !1;
    if (t === this.reservedGroup && e === this.reservedIndex || t === this.reservedIdleGroup && e === this.reservedIdleIndex)
      return yt.log(this.tag, "Motion is already reserved.", this.dump(t, e)), !1;
    if (r === 1) {
      if (this.currentPriority !== 0)
        return yt.log(this.tag, "Cannot start idle motion because another motion is playing.", this.dump(t, e)), !1;
      if (this.reservedIdleGroup !== void 0)
        return yt.log(this.tag, "Cannot start idle motion because another idle motion has reserved.", this.dump(t, e)), !1;
      this.setReservedIdle(t, e);
    } else {
      if (r < 3) {
        if (r <= this.currentPriority)
          return yt.log(this.tag, "Cannot start motion because another motion is playing as an equivalent or higher priority.", this.dump(t, e)), !1;
        if (r <= this.reservePriority)
          return yt.log(this.tag, "Cannot start motion because another motion has reserved as an equivalent or higher priority.", this.dump(t, e)), !1;
      }
      this.setReserved(t, e, r);
    }
    return !0;
  }
  start(t, e, r, n) {
    if (n === 1) {
      if (this.setReservedIdle(void 0, void 0), this.currentPriority !== 0)
        return yt.log(this.tag, "Cannot start idle motion because another motion is playing.", this.dump(e, r)), !1;
    } else {
      if (e !== this.reservedGroup || r !== this.reservedIndex)
        return yt.log(this.tag, "Cannot start motion because another motion has taken the place.", this.dump(e, r)), !1;
      this.setReserved(void 0, void 0, 0);
    }
    return t ? (this.setCurrent(e, r, n), !0) : !1;
  }
  complete() {
    this.setCurrent(void 0, void 0, 0);
  }
  setCurrent(t, e, r) {
    this.currentPriority = r, this.currentGroup = t, this.currentIndex = e;
  }
  setReserved(t, e, r) {
    this.reservePriority = r, this.reservedGroup = t, this.reservedIndex = e;
  }
  setReservedIdle(t, e) {
    this.reservedIdleGroup = t, this.reservedIdleIndex = e;
  }
  isActive(t, e) {
    return t === this.currentGroup && e === this.currentIndex || t === this.reservedGroup && e === this.reservedIndex || t === this.reservedIdleGroup && e === this.reservedIdleIndex;
  }
  reset() {
    this.setCurrent(void 0, void 0, 0), this.setReserved(void 0, void 0, 0), this.setReservedIdle(void 0, void 0);
  }
  shouldRequestIdleMotion() {
    return this.currentGroup === void 0 && this.reservedIdleGroup === void 0;
  }
  shouldOverrideExpression() {
    return !Qt.preserveExpressionOnMotion && this.currentPriority > 1;
  }
  dump(t, e) {
    if (this.debug) {
      const r = [
        "currentPriority",
        "reservePriority",
        "currentGroup",
        "currentIndex",
        "reservedGroup",
        "reservedIndex",
        "reservedIdleGroup",
        "reservedIdleIndex"
      ];
      return `
<Requested> group = "${t}", index = ${e}
` + r.map((n) => "[" + n + "] " + this[n]).join(`
`);
    }
    return "";
  }
}
const xx = "SoundManager", bx = 0.5;
class br {
  static get volume() {
    return this._volume;
  }
  static set volume(t) {
    this._volume = (t > 1 ? 1 : t < 0 ? 0 : t) || 0, this.audios.forEach((e) => e.volume = this._volume);
  }
  static add(t, e, r) {
    const n = new Audio(t);
    return n.volume = this._volume, n.preload = "auto", n.addEventListener("ended", () => {
      this.dispose(n), e == null || e();
    }), n.addEventListener("error", (s) => {
      this.dispose(n), yt.warn(xx, `Error occurred on "${t}"`, s.error), r == null || r(s.error);
    }), this.audios.push(n), n;
  }
  static play(t) {
    return new Promise((e, r) => {
      var n;
      (n = t.play()) == null || n.catch((s) => {
        t.dispatchEvent(new ErrorEvent("error", { error: s })), r(s);
      }), t.readyState === t.HAVE_ENOUGH_DATA ? e() : t.addEventListener("canplaythrough", e);
    });
  }
  static dispose(t) {
    t.pause(), t.removeAttribute("src"), vx(this.audios, t);
  }
  static destroy() {
    for (let t = this.audios.length - 1; t >= 0; t--)
      this.dispose(this.audios[t]);
  }
}
br.audios = [];
br._volume = bx;
class Mo extends ir {
  constructor(t, e) {
    super(), this.motionGroups = {}, this.state = new yx(), this.playing = !1, this.destroyed = !1, this.settings = t, this.tag = `MotionManager(${t.name})`, this.state.tag = this.tag;
  }
  init(t) {
    t != null && t.idleMotionGroup && (this.groups.idle = t.idleMotionGroup), this.setupMotions(t), this.stopAllMotions();
  }
  setupMotions(t) {
    for (const r of Object.keys(this.definitions))
      this.motionGroups[r] = [];
    let e;
    switch (t == null ? void 0 : t.motionPreload) {
      case "NONE":
        return;
      case "ALL":
        e = Object.keys(this.definitions);
        break;
      case "IDLE":
      default:
        e = [this.groups.idle];
        break;
    }
    for (const r of e)
      if (this.definitions[r])
        for (let n = 0; n < this.definitions[r].length; n++)
          this.loadMotion(r, n).then();
  }
  loadMotion(t, e) {
    return Mt(this, null, function* () {
      var r;
      if (!((r = this.definitions[t]) != null && r[e])) {
        yt.warn(this.tag, `Undefined motion at "${t}"[${e}]`);
        return;
      }
      if (this.motionGroups[t][e] === null) {
        yt.warn(this.tag, `Cannot start motion at "${t}"[${e}] because it's already failed in loading.`);
        return;
      }
      if (this.motionGroups[t][e])
        return this.motionGroups[t][e];
      const n = yield this._loadMotion(t, e);
      if (!this.destroyed)
        return this.motionGroups[t][e] = n ?? null, n;
    });
  }
  _loadMotion(t, e) {
    throw new Error("Not implemented.");
  }
  startMotion(t, e) {
    return Mt(this, arguments, function* (r, n, s = no.NORMAL) {
      var a;
      if (!this.state.reserve(r, n, s))
        return !1;
      const o = (a = this.definitions[r]) == null ? void 0 : a[n];
      if (!o)
        return !1;
      this.currentAudio && br.dispose(this.currentAudio);
      let h;
      if (Qt.sound) {
        const u = this.getSoundFile(o);
        if (u)
          try {
            h = br.add(this.settings.resolveURL(u), () => this.currentAudio = void 0, () => this.currentAudio = void 0), this.currentAudio = h;
          } catch (c) {
            yt.warn(this.tag, "Failed to create audio", u, c);
          }
      }
      const l = yield this.loadMotion(r, n);
      if (h) {
        const u = br.play(h).catch((c) => yt.warn(this.tag, "Failed to play audio", h.src, c));
        Qt.motionSync && (yield u);
      }
      return this.state.start(l, r, n, s) ? (yt.log(this.tag, "Start motion:", this.getMotionName(o)), this.emit("motionStart", r, n, h), this.state.shouldOverrideExpression() && this.expressionManager && this.expressionManager.resetExpression(), this.playing = !0, this._startMotion(l), !0) : (h && (br.dispose(h), this.currentAudio = void 0), !1);
    });
  }
  startRandomMotion(t, e) {
    return Mt(this, null, function* () {
      const r = this.definitions[t];
      if (r != null && r.length) {
        const n = [];
        for (let s = 0; s < r.length; s++)
          this.motionGroups[t][s] !== null && !this.state.isActive(t, s) && n.push(s);
        if (n.length) {
          const s = Math.floor(Math.random() * n.length);
          return this.startMotion(t, n[s], e);
        }
      }
      return !1;
    });
  }
  stopAllMotions() {
    this._stopAllMotions(), this.state.reset(), this.currentAudio && (br.dispose(this.currentAudio), this.currentAudio = void 0);
  }
  update(t, e) {
    var r;
    return this.isFinished() && (this.playing && (this.playing = !1, this.emit("motionFinish")), this.state.shouldOverrideExpression() && ((r = this.expressionManager) == null || r.restoreExpression()), this.state.complete(), this.state.shouldRequestIdleMotion() && this.startRandomMotion(this.groups.idle, no.IDLE)), this.updateParameters(t, e);
  }
  destroy() {
    var t;
    this.destroyed = !0, this.emit("destroy"), this.stopAllMotions(), (t = this.expressionManager) == null || t.destroy();
    const e = this;
    e.definitions = void 0, e.motionGroups = void 0;
  }
}
const Tx = { x: 0, y: 0, width: 0, height: 0 };
class Ex extends ir {
  constructor() {
    super(...arguments), this.focusController = new _x(), this.originalWidth = 0, this.originalHeight = 0, this.width = 0, this.height = 0, this.localTransform = new At(), this.drawingMatrix = new At(), this.hitAreas = {}, this.textureFlipY = !1, this.viewport = [0, 0, 0, 0], this.destroyed = !1;
  }
  init() {
    this.setupLayout(), this.setupHitAreas();
  }
  setupLayout() {
    const t = this, e = this.getSize();
    t.originalWidth = e[0], t.originalHeight = e[1];
    const r = Object.assign({
      width: Kl,
      height: Jl
    }, this.getLayout());
    this.localTransform.scale(r.width / Kl, r.height / Jl), t.width = this.originalWidth * this.localTransform.a, t.height = this.originalHeight * this.localTransform.d;
    const n = r.x !== void 0 && r.x - r.width / 2 || r.centerX !== void 0 && r.centerX || r.left !== void 0 && r.left - r.width / 2 || r.right !== void 0 && r.right + r.width / 2 || 0, s = r.y !== void 0 && r.y - r.height / 2 || r.centerY !== void 0 && r.centerY || r.top !== void 0 && r.top - r.height / 2 || r.bottom !== void 0 && r.bottom + r.height / 2 || 0;
    this.localTransform.translate(this.width * n, -this.height * s);
  }
  setupHitAreas() {
    const t = this.getHitAreaDefs().filter((e) => e.index >= 0);
    for (const e of t)
      this.hitAreas[e.name] = e;
  }
  hitTest(t, e) {
    return Object.keys(this.hitAreas).filter((r) => this.isHit(r, t, e));
  }
  isHit(t, e, r) {
    if (!this.hitAreas[t])
      return !1;
    const n = this.hitAreas[t].index, s = this.getDrawableBounds(n, Tx);
    return s.x <= e && e <= s.x + s.width && s.y <= r && r <= s.y + s.height;
  }
  getDrawableBounds(t, e) {
    const r = this.getDrawableVertices(t);
    let n = r[0], s = r[0], a = r[1], o = r[1];
    for (let h = 0; h < r.length; h += 2) {
      const l = r[h], u = r[h + 1];
      n = Math.min(l, n), s = Math.max(l, s), a = Math.min(u, a), o = Math.max(u, o);
    }
    return e ?? (e = {}), e.x = n, e.y = a, e.width = s - n, e.height = o - a, e;
  }
  updateTransform(t) {
    this.drawingMatrix.copyFrom(t).append(this.localTransform);
  }
  update(t, e) {
    this.focusController.update(t);
  }
  destroy() {
    this.destroyed = !0, this.emit("destroy"), this.motionManager.destroy(), this.motionManager = void 0;
  }
}
const Sx = "XHRLoader";
class eu extends Error {
  constructor(t, e, r, n = !1) {
    super(t), this.url = e, this.status = r, this.aborted = n;
  }
}
const Wt = class {
  static createXHR(i, t, e, r, n) {
    const s = new XMLHttpRequest();
    if (Wt.allXhrSet.add(s), i) {
      let a = Wt.xhrMap.get(i);
      a ? a.add(s) : (a = /* @__PURE__ */ new Set([s]), Wt.xhrMap.set(i, a)), i.listeners("destroy").includes(Wt.cancelXHRs) || i.once("destroy", Wt.cancelXHRs);
    }
    return s.open("GET", t), s.responseType = e, s.onload = () => {
      (s.status === 200 || s.status === 0) && s.response ? r(s.response) : s.onerror();
    }, s.onerror = () => {
      yt.warn(Sx, `Failed to load resource as ${s.responseType} (Status ${s.status}): ${t}`), n(new eu("Network error.", t, s.status));
    }, s.onabort = () => n(new eu("Aborted.", t, s.status, !0)), s.onloadend = () => {
      var a;
      Wt.allXhrSet.delete(s), i && ((a = Wt.xhrMap.get(i)) == null || a.delete(s));
    }, s;
  }
  static cancelXHRs() {
    var i;
    (i = Wt.xhrMap.get(this)) == null || i.forEach((t) => {
      t.abort(), Wt.allXhrSet.delete(t);
    }), Wt.xhrMap.delete(this);
  }
  static release() {
    Wt.allXhrSet.forEach((i) => i.abort()), Wt.allXhrSet.clear(), Wt.xhrMap = /* @__PURE__ */ new WeakMap();
  }
};
let Ln = Wt;
Ln.xhrMap = /* @__PURE__ */ new WeakMap();
Ln.allXhrSet = /* @__PURE__ */ new Set();
Ln.loader = (i, t) => new Promise((e, r) => {
  Wt.createXHR(i.target, i.settings ? i.settings.resolveURL(i.url) : i.url, i.type, (s) => {
    i.result = s, e();
  }, r).send();
});
function _c(i, t) {
  let e = -1;
  return r(0);
  function r(n, s) {
    if (s)
      return Promise.reject(s);
    if (n <= e)
      return Promise.reject(new Error("next() called multiple times"));
    e = n;
    const a = i[n];
    if (!a)
      return Promise.resolve();
    try {
      return Promise.resolve(a(t, r.bind(null, n + 1)));
    } catch (o) {
      return Promise.reject(o);
    }
  }
}
class rr {
  static load(t) {
    return _c(this.middlewares, t).then(() => t.result);
  }
}
rr.middlewares = [Ln.loader];
function wx(i, t = {}) {
  var e;
  const r = { resourceOptions: { crossorigin: t.crossOrigin } };
  if (lt.fromURL)
    return lt.fromURL(i, r).catch((a) => {
      if (a instanceof Error)
        throw a;
      const o = new Error("Texture loading error");
      throw o.event = a, o;
    });
  r.resourceOptions.autoLoad = !1;
  const n = lt.from(i, r);
  if (n.baseTexture.valid)
    return Promise.resolve(n);
  const s = n.baseTexture.resource;
  return (e = s._live2d_load) != null || (s._live2d_load = new Promise((a, o) => {
    const h = (l) => {
      s.source.removeEventListener("error", h);
      const u = new Error("Texture loading error");
      u.event = l, o(u);
    };
    s.source.addEventListener("error", h), s.load().then(() => a(n)).catch(h);
  })), s._live2d_load;
}
const ru = "Live2DFactory", yc = (i, t) => Mt(void 0, null, function* () {
  if (typeof i.source == "string") {
    const e = yield rr.load({
      url: i.source,
      type: "json",
      target: i.live2dModel
    });
    e.url = i.source, i.source = e, i.live2dModel.emit("settingsJSONLoaded", e);
  }
  return t();
}), xc = (i, t) => Mt(void 0, null, function* () {
  if (i.source instanceof Po)
    return i.settings = i.source, t();
  if (typeof i.source == "object") {
    const e = It.findRuntime(i.source);
    if (e) {
      const r = e.createModelSettings(i.source);
      return i.settings = r, i.live2dModel.emit("settingsLoaded", r), t();
    }
  }
  throw new TypeError("Unknown settings format.");
}), bc = (i, t) => {
  if (i.settings) {
    const e = It.findRuntime(i.settings);
    if (e)
      return e.ready().then(t);
  }
  return t();
}, Tc = (i, t) => Mt(void 0, null, function* () {
  yield t();
  const e = i.internalModel;
  if (e) {
    const r = i.settings, n = It.findRuntime(r);
    if (n) {
      const s = [];
      r.pose && s.push(rr.load({
        settings: r,
        url: r.pose,
        type: "json",
        target: e
      }).then((a) => {
        e.pose = n.createPose(e.coreModel, a), i.live2dModel.emit("poseLoaded", e.pose);
      }).catch((a) => {
        i.live2dModel.emit("poseLoadError", a), yt.warn(ru, "Failed to load pose.", a);
      })), r.physics && s.push(rr.load({
        settings: r,
        url: r.physics,
        type: "json",
        target: e
      }).then((a) => {
        e.physics = n.createPhysics(e.coreModel, a), i.live2dModel.emit("physicsLoaded", e.physics);
      }).catch((a) => {
        i.live2dModel.emit("physicsLoadError", a), yt.warn(ru, "Failed to load physics.", a);
      })), s.length && (yield Promise.all(s));
    }
  }
}), Ec = (i, t) => Mt(void 0, null, function* () {
  if (i.settings) {
    const e = i.live2dModel, r = i.settings.textures.map((n) => {
      const s = i.settings.resolveURL(n);
      return wx(s, { crossOrigin: i.options.crossOrigin });
    });
    if (yield t(), i.internalModel)
      e.internalModel = i.internalModel, e.emit("modelLoaded", i.internalModel);
    else
      throw new TypeError("Missing internal model.");
    e.textures = yield Promise.all(r), e.emit("textureLoaded", e.textures);
  } else
    throw new TypeError("Missing settings.");
}), Sc = (i, t) => Mt(void 0, null, function* () {
  const e = i.settings;
  if (e instanceof Po) {
    const r = It.findRuntime(e);
    if (!r)
      throw new TypeError("Unknown model settings.");
    const n = yield rr.load({
      settings: e,
      url: e.moc,
      type: "arraybuffer",
      target: i.live2dModel
    });
    if (!r.isValidMoc(n))
      throw new Error("Invalid moc data");
    const s = r.createCoreModel(n);
    return i.internalModel = r.createInternalModel(s, e, i.options), t();
  }
  throw new TypeError("Missing settings.");
}), Xt = class {
  static registerRuntime(i) {
    Xt.runtimes.push(i), Xt.runtimes.sort((t, e) => e.version - t.version);
  }
  static findRuntime(i) {
    for (const t of Xt.runtimes)
      if (t.test(i))
        return t;
  }
  static setupLive2DModel(i, t, e) {
    return Mt(this, null, function* () {
      const r = new Promise((a) => i.once("textureLoaded", a)), n = new Promise((a) => i.once("modelLoaded", a)), s = Promise.all([r, n]).then(() => i.emit("ready"));
      yield _c(Xt.live2DModelMiddlewares, {
        live2dModel: i,
        source: t,
        options: e || {}
      }), yield s, i.emit("load");
    });
  }
  static loadMotion(i, t, e) {
    var r, n;
    const s = (a) => i.emit("motionLoadError", t, e, a);
    try {
      const a = (r = i.definitions[t]) == null ? void 0 : r[e];
      if (!a)
        return Promise.resolve(void 0);
      i.listeners("destroy").includes(Xt.releaseTasks) || i.once("destroy", Xt.releaseTasks);
      let o = Xt.motionTasksMap.get(i);
      o || (o = {}, Xt.motionTasksMap.set(i, o));
      let h = o[t];
      h || (h = [], o[t] = h);
      const l = i.getMotionFile(a);
      return (n = h[e]) != null || (h[e] = rr.load({
        url: l,
        settings: i.settings,
        type: i.motionDataType,
        target: i
      }).then((u) => {
        var c;
        const f = (c = Xt.motionTasksMap.get(i)) == null ? void 0 : c[t];
        f && delete f[e];
        const p = i.createMotion(u, t, a);
        return i.emit("motionLoaded", t, e, p), p;
      }).catch((u) => {
        yt.warn(i.tag, `Failed to load motion: ${l}
`, u), s(u);
      })), h[e];
    } catch (a) {
      yt.warn(i.tag, `Failed to load motion at "${t}"[${e}]
`, a), s(a);
    }
    return Promise.resolve(void 0);
  }
  static loadExpression(i, t) {
    var e;
    const r = (n) => i.emit("expressionLoadError", t, n);
    try {
      const n = i.definitions[t];
      if (!n)
        return Promise.resolve(void 0);
      i.listeners("destroy").includes(Xt.releaseTasks) || i.once("destroy", Xt.releaseTasks);
      let s = Xt.expressionTasksMap.get(i);
      s || (s = [], Xt.expressionTasksMap.set(i, s));
      const a = i.getExpressionFile(n);
      return (e = s[t]) != null || (s[t] = rr.load({
        url: a,
        settings: i.settings,
        type: "json",
        target: i
      }).then((o) => {
        const h = Xt.expressionTasksMap.get(i);
        h && delete h[t];
        const l = i.createExpression(o, n);
        return i.emit("expressionLoaded", t, l), l;
      }).catch((o) => {
        yt.warn(i.tag, `Failed to load expression: ${a}
`, o), r(o);
      })), s[t];
    } catch (n) {
      yt.warn(i.tag, `Failed to load expression at [${t}]
`, n), r(n);
    }
    return Promise.resolve(void 0);
  }
  static releaseTasks() {
    this instanceof Mo ? Xt.motionTasksMap.delete(this) : Xt.expressionTasksMap.delete(this);
  }
};
let It = Xt;
It.runtimes = [];
It.urlToJSON = yc;
It.jsonToSettings = xc;
It.waitUntilReady = bc;
It.setupOptionals = Tc;
It.setupEssentials = Ec;
It.createInternalModel = Sc;
It.live2DModelMiddlewares = [
  yc,
  xc,
  bc,
  Tc,
  Ec,
  Sc
];
It.motionTasksMap = /* @__PURE__ */ new WeakMap();
It.expressionTasksMap = /* @__PURE__ */ new WeakMap();
Mo.prototype._loadMotion = function(i, t) {
  return It.loadMotion(this, i, t);
};
gc.prototype._loadExpression = function(i) {
  return It.loadExpression(this, i);
};
class Px {
  constructor() {
    this._autoInteract = !1;
  }
  get autoInteract() {
    return this._autoInteract;
  }
  set autoInteract(t) {
    t !== this._autoInteract && (t ? this.on("pointertap", iu, this) : this.off("pointertap", iu, this), this._autoInteract = t);
  }
  registerInteraction(t) {
    t !== this.interactionManager && (this.unregisterInteraction(), this._autoInteract && t && (this.interactionManager = t, t.on("pointermove", nu, this)));
  }
  unregisterInteraction() {
    var t;
    this.interactionManager && ((t = this.interactionManager) == null || t.off("pointermove", nu, this), this.interactionManager = void 0);
  }
}
function iu(i) {
  this.tap(i.data.global.x, i.data.global.y);
}
function nu(i) {
  this.focus(i.data.global.x, i.data.global.y);
}
class Mx extends co {
}
const ie = new bt(), Cx = new At();
let qe;
class Co extends _e {
  constructor(t) {
    super(), this.tag = "Live2DModel(uninitialized)", this.textures = [], this.transform = new Mx(), this.anchor = new Tr(this.onAnchorChange, this, 0, 0), this.glContextID = -1, this.elapsedTime = performance.now(), this.deltaTime = 0, this._autoUpdate = !1, this.once("modelLoaded", () => this.init(t));
  }
  static from(t, e) {
    const r = new this(e);
    return It.setupLive2DModel(r, t, e).then(() => r);
  }
  static fromSync(t, e) {
    const r = new this(e);
    return It.setupLive2DModel(r, t, e).then(e == null ? void 0 : e.onLoad).catch(e == null ? void 0 : e.onError), r;
  }
  static registerTicker(t) {
    qe = t;
  }
  get autoUpdate() {
    return this._autoUpdate;
  }
  set autoUpdate(t) {
    var e;
    qe || (qe = (e = window.PIXI) == null ? void 0 : e.Ticker), t ? this._destroyed || (qe ? (qe.shared.add(this.onTickerUpdate, this), this._autoUpdate = !0) : yt.warn(this.tag, "No Ticker registered, please call Live2DModel.registerTicker(Ticker).")) : (qe == null || qe.shared.remove(this.onTickerUpdate, this), this._autoUpdate = !1);
  }
  init(t) {
    this.tag = `Live2DModel(${this.internalModel.settings.name})`;
    const e = Object.assign({
      autoUpdate: !0,
      autoInteract: !0
    }, t);
    e.autoInteract && (this.interactive = !0), this.autoInteract = e.autoInteract, this.autoUpdate = e.autoUpdate;
  }
  onAnchorChange() {
    this.pivot.set(this.anchor.x * this.internalModel.width, this.anchor.y * this.internalModel.height);
  }
  motion(t, e, r) {
    return e === void 0 ? this.internalModel.motionManager.startRandomMotion(t, r) : this.internalModel.motionManager.startMotion(t, e, r);
  }
  expression(t) {
    return this.internalModel.motionManager.expressionManager ? t === void 0 ? this.internalModel.motionManager.expressionManager.setRandomExpression() : this.internalModel.motionManager.expressionManager.setExpression(t) : Promise.resolve(!1);
  }
  focus(t, e, r = !1) {
    ie.x = t, ie.y = e, this.toModelPosition(ie, ie, !0);
    let n = ie.x / this.internalModel.originalWidth * 2 - 1, s = ie.y / this.internalModel.originalHeight * 2 - 1, a = Math.atan2(s, n);
    this.internalModel.focusController.focus(Math.cos(a), -Math.sin(a), r);
  }
  tap(t, e) {
    const r = this.hitTest(t, e);
    r.length && (yt.log(this.tag, "Hit", r), this.emit("hit", r));
  }
  hitTest(t, e) {
    return ie.x = t, ie.y = e, this.toModelPosition(ie, ie), this.internalModel.hitTest(ie.x, ie.y);
  }
  toModelPosition(t, e = t.clone(), r) {
    return r || (this._recursivePostUpdateTransform(), this.parent ? this.displayObjectUpdateTransform() : (this.parent = this._tempDisplayObjectParent, this.displayObjectUpdateTransform(), this.parent = null)), this.transform.worldTransform.applyInverse(t, e), this.internalModel.localTransform.applyInverse(e, e), e;
  }
  containsPoint(t) {
    return this.getBounds(!0).contains(t.x, t.y);
  }
  _calculateBounds() {
    this._bounds.addFrame(this.transform, 0, 0, this.internalModel.width, this.internalModel.height);
  }
  onTickerUpdate() {
    this.update(qe.shared.deltaMS);
  }
  update(t) {
    this.deltaTime += t, this.elapsedTime += t;
  }
  _render(t) {
    this.registerInteraction(t.plugins.interaction), t.batch.reset(), t.geometry.reset(), t.shader.reset(), t.state.reset();
    let e = !1;
    this.glContextID !== t.CONTEXT_UID && (this.glContextID = t.CONTEXT_UID, this.internalModel.updateWebGLContext(t.gl, this.glContextID), e = !0);
    for (let s = 0; s < this.textures.length; s++) {
      const a = this.textures[s];
      a.valid && ((e || !a.baseTexture._glTextures[this.glContextID]) && (t.gl.pixelStorei(WebGLRenderingContext.UNPACK_FLIP_Y_WEBGL, this.internalModel.textureFlipY), t.texture.bind(a.baseTexture, 0)), this.internalModel.bindTexture(s, a.baseTexture._glTextures[this.glContextID].texture), a.baseTexture.touched = t.textureGC.count);
    }
    const r = t.framebuffer.viewport;
    this.internalModel.viewport = [r.x, r.y, r.width, r.height], this.deltaTime && (this.internalModel.update(this.deltaTime, this.elapsedTime), this.deltaTime = 0);
    const n = Cx.copyFrom(t.globalUniforms.uniforms.projectionMatrix).append(this.worldTransform);
    this.internalModel.updateTransform(n), this.internalModel.draw(t.gl), t.state.reset(), t.texture.reset();
  }
  destroy(t) {
    this.emit("destroy"), this.autoUpdate = !1, this.unregisterInteraction(), t != null && t.texture && this.textures.forEach((e) => e.destroy(t.baseTexture)), this.internalModel.destroy(), super.destroy(t);
  }
}
mc(Co, [Px]);
const Me = class {
  static resolveURL(i, t) {
    var e;
    const r = (e = Me.filesMap[i]) == null ? void 0 : e[t];
    if (r === void 0)
      throw new Error("Cannot find this file from uploaded files: " + t);
    return r;
  }
  static upload(i, t) {
    return Mt(this, null, function* () {
      const e = {};
      for (const r of t.getDefinedFiles()) {
        const n = decodeURI(He.resolve(t.url, r)), s = i.find((a) => a.webkitRelativePath === n);
        s && (e[r] = URL.createObjectURL(s));
      }
      Me.filesMap[t._objectURL] = e;
    });
  }
  static createSettings(i) {
    return Mt(this, null, function* () {
      const t = i.find((a) => a.name.endsWith("model.json") || a.name.endsWith("model3.json"));
      if (!t)
        throw new TypeError("Settings file not found");
      const e = yield Me.readText(t), r = JSON.parse(e);
      r.url = t.webkitRelativePath;
      const n = It.findRuntime(r);
      if (!n)
        throw new Error("Unknown settings JSON");
      const s = n.createModelSettings(r);
      return s._objectURL = URL.createObjectURL(t), s;
    });
  }
  static readText(i) {
    return Mt(this, null, function* () {
      return new Promise((t, e) => {
        const r = new FileReader();
        r.onload = () => t(r.result), r.onerror = e, r.readAsText(i, "utf8");
      });
    });
  }
};
let Ao = Me;
Ao.filesMap = {};
Ao.factory = (i, t) => Mt(void 0, null, function* () {
  if (Array.isArray(i.source) && i.source[0] instanceof File) {
    const e = i.source;
    let r = e.settings;
    if (!r)
      r = yield Me.createSettings(e);
    else if (!r._objectURL)
      throw new Error('"_objectURL" must be specified in ModelSettings');
    r.validateFiles(e.map((n) => encodeURI(n.webkitRelativePath))), yield Me.upload(e, r), r.resolveURL = function(n) {
      return Me.resolveURL(this._objectURL, n);
    }, i.source = r, i.live2dModel.once("modelLoaded", (n) => {
      n.once("destroy", function() {
        const s = this.settings._objectURL;
        if (URL.revokeObjectURL(s), Me.filesMap[s])
          for (const a of Object.values(Me.filesMap[s]))
            URL.revokeObjectURL(a);
        delete Me.filesMap[s];
      });
    });
  }
  return t();
});
It.live2DModelMiddlewares.unshift(Ao.factory);
const Zt = class {
  static unzip(i, t) {
    return Mt(this, null, function* () {
      const e = yield Zt.getFilePaths(i), r = [];
      for (const s of t.getDefinedFiles()) {
        const a = decodeURI(He.resolve(t.url, s));
        e.includes(a) && r.push(a);
      }
      const n = yield Zt.getFiles(i, r);
      for (let s = 0; s < n.length; s++) {
        const a = r[s], o = n[s];
        Object.defineProperty(o, "webkitRelativePath", {
          value: a
        });
      }
      return n;
    });
  }
  static createSettings(i) {
    return Mt(this, null, function* () {
      const e = (yield Zt.getFilePaths(i)).find((a) => a.endsWith("model.json") || a.endsWith("model3.json"));
      if (!e)
        throw new Error("Settings file not found");
      const r = yield Zt.readText(i, e);
      if (!r)
        throw new Error("Empty settings file: " + e);
      const n = JSON.parse(r);
      n.url = e;
      const s = It.findRuntime(n);
      if (!s)
        throw new Error("Unknown settings JSON");
      return s.createModelSettings(n);
    });
  }
  static zipReader(i, t) {
    return Mt(this, null, function* () {
      throw new Error("Not implemented");
    });
  }
  static getFilePaths(i) {
    return Mt(this, null, function* () {
      throw new Error("Not implemented");
    });
  }
  static getFiles(i, t) {
    return Mt(this, null, function* () {
      throw new Error("Not implemented");
    });
  }
  static readText(i, t) {
    return Mt(this, null, function* () {
      throw new Error("Not implemented");
    });
  }
  static releaseReader(i) {
  }
};
let Bn = Zt;
Bn.ZIP_PROTOCOL = "zip://";
Bn.uid = 0;
Bn.factory = (i, t) => Mt(void 0, null, function* () {
  const e = i.source;
  let r, n, s;
  if (typeof e == "string" && (e.endsWith(".zip") || e.startsWith(Zt.ZIP_PROTOCOL)) ? (e.startsWith(Zt.ZIP_PROTOCOL) ? r = e.slice(Zt.ZIP_PROTOCOL.length) : r = e, n = yield rr.load({
    url: r,
    type: "blob",
    target: i.live2dModel
  })) : Array.isArray(e) && e.length === 1 && e[0] instanceof File && e[0].name.endsWith(".zip") && (n = e[0], r = URL.createObjectURL(n), s = e.settings), n) {
    if (!n.size)
      throw new Error("Empty zip file");
    const a = yield Zt.zipReader(n, r);
    s || (s = yield Zt.createSettings(a)), s._objectURL = Zt.ZIP_PROTOCOL + Zt.uid + "/" + s.url;
    const o = yield Zt.unzip(a, s);
    o.settings = s, i.source = o, r.startsWith("blob:") && i.live2dModel.once("modelLoaded", (h) => {
      h.once("destroy", function() {
        URL.revokeObjectURL(r);
      });
    }), Zt.releaseReader(a);
  }
  return t();
});
It.live2DModelMiddlewares.unshift(Bn.factory);
if (!window.Live2DCubismCore)
  throw new Error("Could not find Cubism 4 runtime. This plugin requires live2dcubismcore.js to be loaded.");
class Ax extends gc {
  constructor(t, e) {
    var r;
    super(t, e), this.queueManager = new fc(), this.definitions = (r = t.expressions) != null ? r : [], this.init();
  }
  isFinished() {
    return this.queueManager.isFinished();
  }
  getExpressionIndex(t) {
    return this.definitions.findIndex((e) => e.Name === t);
  }
  getExpressionFile(t) {
    return t.File;
  }
  createExpression(t, e) {
    return bo.create(t);
  }
  _setExpression(t) {
    return this.queueManager.startMotion(t, !1, performance.now());
  }
  stopAllExpressions() {
    this.queueManager.stopAllMotions();
  }
  updateParameters(t, e) {
    return this.queueManager.doUpdateMotion(t, e);
  }
}
class zr extends Po {
  constructor(t) {
    if (super(t), !zr.isValidJSON(t))
      throw new TypeError("Invalid JSON.");
    Object.assign(this, new vc(t));
  }
  static isValidJSON(t) {
    var e;
    return !!(t != null && t.FileReferences) && typeof t.FileReferences.Moc == "string" && ((e = t.FileReferences.Textures) == null ? void 0 : e.length) > 0 && t.FileReferences.Textures.every((r) => typeof r == "string");
  }
  replaceFiles(t) {
    if (super.replaceFiles(t), this.motions)
      for (const [e, r] of Object.entries(this.motions))
        for (let n = 0; n < r.length; n++)
          r[n].File = t(r[n].File, `motions.${e}[${n}].File`), r[n].Sound !== void 0 && (r[n].Sound = t(r[n].Sound, `motions.${e}[${n}].Sound`));
    if (this.expressions)
      for (let e = 0; e < this.expressions.length; e++)
        this.expressions[e].File = t(this.expressions[e].File, `expressions[${e}].File`);
  }
}
mc(zr, [vc]);
class Ix extends Mo {
  constructor(t, e) {
    var r;
    super(t, e), this.groups = { idle: "Idle" }, this.motionDataType = "json", this.queueManager = new fc(), this.definitions = (r = t.motions) != null ? r : {}, this.eyeBlinkIds = t.getEyeBlinkParameters() || [], this.lipSyncIds = t.getLipSyncParameters() || [], this.init(e);
  }
  init(t) {
    super.init(t), this.settings.expressions && (this.expressionManager = new Ax(this.settings, t)), this.queueManager.setEventCallback((e, r, n) => {
      this.emit("motion:" + r);
    });
  }
  isFinished() {
    return this.queueManager.isFinished();
  }
  _startMotion(t, e) {
    return t.setFinishedMotionHandler(e), this.queueManager.stopAllMotions(), this.queueManager.startMotion(t, !1, performance.now());
  }
  _stopAllMotions() {
    this.queueManager.stopAllMotions();
  }
  createMotion(t, e, r) {
    const n = Eo.create(t), s = new cc(t), a = (e === this.groups.idle ? Qt.idleMotionFadingDuration : Qt.motionFadingDuration) / 1e3;
    return s.getMotionFadeInTime() === void 0 && n.setFadeInTime(r.FadeInTime > 0 ? r.FadeInTime : a), s.getMotionFadeOutTime() === void 0 && n.setFadeOutTime(r.FadeOutTime > 0 ? r.FadeOutTime : a), n.setEffectIds(this.eyeBlinkIds, this.lipSyncIds), n;
  }
  getMotionFile(t) {
    return t.File;
  }
  getMotionName(t) {
    return t.File;
  }
  getSoundFile(t) {
    return t.Sound;
  }
  updateParameters(t, e) {
    return this.queueManager.doUpdateMotion(t, e);
  }
  destroy() {
    super.destroy(), this.queueManager.release(), this.queueManager = void 0;
  }
}
const su = new oe();
class Rx extends Ex {
  constructor(t, e, r) {
    super(), this.lipSync = !0, this.breath = go.create(), this.renderer = new pc(), this.idParamAngleX = ox, this.idParamAngleY = hx, this.idParamAngleZ = lx, this.idParamEyeBallX = ux, this.idParamEyeBallY = cx, this.idParamBodyAngleX = fx, this.idParamBreath = dx, this.pixelsPerUnit = 1, this.centeringTransform = new At(), this.coreModel = t, this.settings = e, this.motionManager = new Ix(e, r), this.init();
  }
  init() {
    var t;
    super.init(), ((t = this.settings.getEyeBlinkParameters()) == null ? void 0 : t.length) > 0 && (this.eyeBlink = lc.create(this.settings)), this.breath.setParameters([
      new ai(this.idParamAngleX, 0, 15, 6.5345, 0.5),
      new ai(this.idParamAngleY, 0, 8, 3.5345, 0.5),
      new ai(this.idParamAngleZ, 0, 10, 5.5345, 0.5),
      new ai(this.idParamBodyAngleX, 0, 4, 15.5345, 0.5),
      new ai(this.idParamBreath, 0, 0.5, 3.2345, 0.5)
    ]), this.renderer.initialize(this.coreModel), this.renderer.setIsPremultipliedAlpha(!0);
  }
  getSize() {
    return [this.coreModel.getModel().canvasinfo.CanvasWidth, this.coreModel.getModel().canvasinfo.CanvasHeight];
  }
  getLayout() {
    const t = {};
    if (this.settings.layout)
      for (const e of Object.keys(this.settings.layout)) {
        const r = e.charAt(0).toLowerCase() + e.slice(1);
        t[r] = this.settings.layout[e];
      }
    return t;
  }
  setupLayout() {
    super.setupLayout(), this.pixelsPerUnit = this.coreModel.getModel().canvasinfo.PixelsPerUnit, this.centeringTransform.scale(this.pixelsPerUnit, this.pixelsPerUnit).translate(this.originalWidth / 2, this.originalHeight / 2);
  }
  updateWebGLContext(t, e) {
    this.renderer.firstDraw = !0, this.renderer._bufferData = {
      vertex: null,
      uv: null,
      index: null
    }, this.renderer.startUp(t), this.renderer._clippingManager._currentFrameNo = e, this.renderer._clippingManager._maskTexture = void 0, jr.getInstance()._shaderSets = [];
  }
  bindTexture(t, e) {
    this.renderer.bindTexture(t, e);
  }
  getHitAreaDefs() {
    var t, e;
    return (e = (t = this.settings.hitAreas) == null ? void 0 : t.map((r) => ({
      id: r.Id,
      name: r.Name,
      index: this.coreModel.getDrawableIndex(r.Id)
    }))) != null ? e : [];
  }
  getDrawableIDs() {
    return this.coreModel.getDrawableIds();
  }
  getDrawableIndex(t) {
    return this.coreModel.getDrawableIndex(t);
  }
  getDrawableVertices(t) {
    if (typeof t == "string" && (t = this.coreModel.getDrawableIndex(t), t === -1))
      throw new TypeError("Unable to find drawable ID: " + t);
    const e = this.coreModel.getDrawableVertices(t).slice();
    for (let r = 0; r < e.length; r += 2)
      e[r] = e[r] * this.pixelsPerUnit + this.originalWidth / 2, e[r + 1] = -e[r + 1] * this.pixelsPerUnit + this.originalHeight / 2;
    return e;
  }
  updateTransform(t) {
    this.drawingMatrix.copyFrom(this.centeringTransform).prepend(this.localTransform).prepend(t);
  }
  update(t, e) {
    var r, n, s, a;
    super.update(t, e), t /= 1e3, e /= 1e3;
    const o = this.coreModel;
    this.emit("beforeMotionUpdate");
    const h = this.motionManager.update(this.coreModel, e);
    this.emit("afterMotionUpdate"), o.saveParameters(), (r = this.motionManager.expressionManager) == null || r.update(o, e), h || (n = this.eyeBlink) == null || n.updateParameters(o, t), this.updateFocus(), this.updateNaturalMovements(t * 1e3, e * 1e3), (s = this.physics) == null || s.evaluate(o, t), (a = this.pose) == null || a.updateParameters(o, t), this.emit("beforeModelUpdate"), o.update(), o.loadParameters();
  }
  updateFocus() {
    this.coreModel.addParameterValueById(this.idParamEyeBallX, this.focusController.x), this.coreModel.addParameterValueById(this.idParamEyeBallY, this.focusController.y), this.coreModel.addParameterValueById(this.idParamAngleX, this.focusController.x * 30), this.coreModel.addParameterValueById(this.idParamAngleY, this.focusController.y * 30), this.coreModel.addParameterValueById(this.idParamAngleZ, this.focusController.x * this.focusController.y * -30), this.coreModel.addParameterValueById(this.idParamBodyAngleX, this.focusController.x * 10);
  }
  updateNaturalMovements(t, e) {
    var r;
    (r = this.breath) == null || r.updateParameters(this.coreModel, t / 1e3);
  }
  draw(t) {
    const e = this.drawingMatrix, r = su.getArray();
    r[0] = e.a, r[1] = e.b, r[4] = -e.c, r[5] = -e.d, r[12] = e.tx, r[13] = e.ty, this.renderer.setMvpMatrix(su), this.renderer.setRenderState(t.getParameter(t.FRAMEBUFFER_BINDING), this.viewport), this.renderer.drawModel();
  }
  destroy() {
    super.destroy(), this.renderer.release(), this.coreModel.release(), this.renderer = void 0, this.coreModel = void 0;
  }
}
let ln, au = 20;
function Ox() {
  return Ti.isStarted() ? Promise.resolve() : (ln ?? (ln = new Promise((i, t) => {
    function e() {
      try {
        Dx(), i();
      } catch (r) {
        if (au--, au < 0) {
          const n = new Error("Failed to start up Cubism 4 framework.");
          n.cause = r, t(n);
          return;
        }
        yt.log("Cubism4", "Startup failed, retrying 10ms later..."), setTimeout(e, 10);
      }
    }
    e();
  })), ln);
}
function Dx(i) {
  i = Object.assign({
    logFunction: console.log,
    loggingLevel: Cr.LogLevel_Verbose
  }, i), Ti.startUp(i), Ti.initialize();
}
It.registerRuntime({
  version: 4,
  ready: Ox,
  test(i) {
    return i instanceof zr || zr.isValidJSON(i);
  },
  isValidMoc(i) {
    if (i.byteLength < 4)
      return !1;
    const t = new Int8Array(i, 0, 4);
    return String.fromCharCode(...t) === "MOC3";
  },
  createModelSettings(i) {
    return new zr(i);
  },
  createCoreModel(i) {
    const t = xo.create(i);
    try {
      const e = t.createModel();
      return e.__moc = t, e;
    } catch (e) {
      try {
        t.release();
      } catch {
      }
      throw e;
    }
  },
  createInternalModel(i, t, e) {
    const r = new Rx(i, t, e), n = i;
    return n.__moc && (r.__moc = n.__moc, delete n.__moc, r.once("destroy", Fx)), r;
  },
  createPhysics(i, t) {
    return So.create(t);
  },
  createPose(i, t) {
    return _o.create(t);
  }
});
function Fx() {
  var i;
  (i = this.__moc) == null || i.release();
}
const Io = {
  // Neutral / reset
  neutral: null,
  calm: null,
  default: null,
  reset: null,
  none: null,
  deadpan: null,
  // Happy family
  soft: "happy",
  gentle: "happy",
  warm: "happy",
  warm_smile: "happy",
  smile: "happy",
  slight_smile: "happy",
  smirk: "happy",
  grin: "happy",
  teasing: "happy",
  joy: "happy",
  excited: "happy",
  cheerful: "happy",
  laugh: "happy",
  // Shy family
  blush: "shy",
  embarrassed: "shy",
  bashful: "shy",
  flustered: "shy",
  love: "shy",
  // Surprised family
  shock: "surprised",
  shocked: "surprised",
  amazed: "surprised",
  wow: "surprised",
  startled: "surprised",
  // Angry family
  annoyed: "angry",
  mad: "angry",
  furious: "angry",
  irritated: "angry",
  pout: "angry",
  tsundere: "angry",
  // Sad family
  down: "sad",
  lonely: "sad",
  crying: "sad",
  depressed: "sad",
  sorry: "sad",
  worried: "sad",
  sigh: "sad",
  // Thinking family
  confused: "thinking",
  curious: "thinking",
  ponder: "thinking",
  hmm: "thinking",
  serious: "thinking",
  focused: "thinking",
  working: "thinking"
};
function Lx(i, t, e = Io) {
  if (i == null || !i.trim())
    return {
      requested: i ?? null,
      resolved: null,
      matchedVia: "reset",
      unmatched: null
    };
  const r = i.trim(), n = r.toLowerCase(), s = /* @__PURE__ */ new Map();
  for (const o of t)
    s.set(o.toLowerCase(), o);
  const a = s.get(n);
  if (a !== void 0)
    return {
      requested: r,
      resolved: a,
      matchedVia: "exact",
      unmatched: null
    };
  if (Object.prototype.hasOwnProperty.call(e, n)) {
    const o = e[n];
    if (o === null)
      return {
        requested: r,
        resolved: null,
        matchedVia: "reset",
        unmatched: null
      };
    const h = s.get(o.toLowerCase());
    return h !== void 0 ? {
      requested: r,
      resolved: h,
      matchedVia: "alias",
      unmatched: null
    } : {
      requested: r,
      resolved: null,
      matchedVia: "fallback",
      unmatched: `${r}->${o}`
    };
  }
  return {
    requested: r,
    resolved: null,
    matchedVia: "fallback",
    unmatched: r
  };
}
const tr = { v: 0.05, a: 0, d: 0 }, wc = {
  kuro: { v: 0, a: -0.1, d: 0.2 },
  haruka: { v: 0.15, a: -0.05, d: 0 },
  rin: { v: 0.2, a: 0.25, d: 0.2 }
}, pn = {
  kuro: {
    neutral: {
      expression: null,
      vad: { v: 0, a: -0.1, d: 0.2 }
    },
    sigh: {
      expression: "sad",
      vad: { v: -0.35, a: -0.45, d: -0.2 },
      auDelta: {
        ParamAngleY: -5,
        ParamBodyAngleY: -2,
        ParamEyeLOpen: -0.22,
        ParamEyeROpen: -0.22
      },
      attackSpeed: 0.75
    },
    smirk: {
      expression: null,
      vad: { v: 0.35, a: 0.15, d: 0.65 },
      auDelta: {
        ParamMouthForm: 0.55,
        ParamEyeLSmile: 0.3,
        ParamEyeRSmile: 0.15,
        ParamBrowLAngle: 0.35,
        ParamBrowRY: 0.28,
        ParamAngleZ: -6
      },
      attackSpeed: 1.15
    },
    deadpan: {
      expression: null,
      vad: { v: -0.15, a: -0.5, d: 0.1 },
      auDelta: {
        ParamEyeLOpen: -0.35,
        ParamEyeROpen: -0.35,
        ParamMouthForm: -0.2,
        ParamAngleZ: 5
      },
      attackSpeed: 0.9
    },
    slight_smile: {
      expression: null,
      vad: { v: 0.35, a: -0.1, d: 0.2 },
      auDelta: {
        ParamMouthForm: 0.45,
        ParamEyeLSmile: 0.35,
        ParamEyeRSmile: 0.35,
        ParamAngleZ: 2.5
      },
      attackSpeed: 0.85
    },
    serious: {
      expression: "thinking",
      vad: { v: -0.05, a: 0.25, d: 0.5 },
      auDelta: {
        ParamBrowLAngle: -0.25,
        ParamBrowRAngle: -0.25,
        ParamBodyAngleY: 2.5
      },
      attackSpeed: 1.1
    }
  },
  haruka: {
    neutral: {
      expression: null,
      vad: { v: 0.15, a: -0.05, d: 0 }
    },
    warm_smile: {
      expression: "happy",
      vad: { v: 0.6, a: 0.1, d: 0 },
      auDelta: {
        ParamAngleZ: 6,
        ParamBodyAngleZ: 2
      },
      attackSpeed: 0.9
    },
    happy: {
      expression: "happy",
      motion: "nod",
      vad: { v: 0.85, a: 0.55, d: 0.1 },
      auDelta: {
        ParamAngleY: 3
      },
      attackSpeed: 1.25
    },
    worried: {
      expression: "sad",
      vad: { v: -0.45, a: 0.2, d: -0.35 },
      auDelta: {
        ParamAngleY: -3,
        ParamBodyAngleY: 2,
        ParamMouthOpenY: 0.12
      },
      attackSpeed: 0.95
    },
    shy: {
      expression: "shy",
      vad: { v: 0.3, a: 0.35, d: -0.55 },
      auDelta: {
        ParamEyeBallX: -0.32,
        ParamAngleZ: -5.5,
        ParamAngleY: -2.5
      },
      attackSpeed: 1
    },
    gentle: {
      expression: "happy",
      motion: "nod",
      vad: { v: 0.55, a: -0.2, d: 0.1 },
      auDelta: {
        ParamEyeLOpen: -0.12,
        ParamEyeROpen: -0.12,
        ParamAngleZ: 4
      },
      attackSpeed: 0.75
    }
  },
  rin: {
    neutral: {
      expression: null,
      vad: { v: 0.2, a: 0.25, d: 0.2 }
    },
    grin: {
      expression: "happy",
      vad: { v: 0.7, a: 0.45, d: 0.55 },
      auDelta: {
        ParamAngleY: 5,
        ParamBrowLY: 0.2,
        ParamBrowRY: 0.2
      },
      attackSpeed: 1.25
    },
    excited: {
      expression: "happy",
      motion: "wave",
      vad: { v: 0.9, a: 0.9, d: 0.45 },
      auDelta: {
        ParamBrowLY: 0.35,
        ParamBrowRY: 0.35,
        ParamAngleY: 4
      },
      attackSpeed: 1.5
    },
    teasing: {
      expression: "happy",
      vad: { v: 0.55, a: 0.4, d: 0.6 },
      auDelta: {
        ParamAngleZ: 8,
        ParamBodyAngleZ: 3,
        ParamEyeROpen: -0.25
      },
      attackSpeed: 1.2
    },
    shocked: {
      expression: "surprised",
      vad: { v: -0.1, a: 0.9, d: -0.4 },
      auDelta: {
        ParamAngleY: 4,
        ParamBodyAngleY: -3
      },
      attackSpeed: 2
    },
    laugh: {
      expression: "happy_closed",
      fallbackExpression: "happy",
      motion: "nod",
      vad: { v: 0.95, a: 0.85, d: 0.3 },
      auDelta: {
        ParamAngleZ: 4
      },
      attackSpeed: 1.45
    }
  }
}, hi = {
  neutral: { expression: null, vad: { ...tr } },
  happy: { expression: "happy", vad: { v: 0.75, a: 0.45, d: 0.2 } },
  happy_closed: {
    expression: "happy_closed",
    fallbackExpression: "happy",
    vad: { v: 0.9, a: 0.65, d: 0.2 }
  },
  shy: {
    expression: "shy",
    vad: { v: 0.25, a: 0.3, d: -0.5 },
    auDelta: { ParamEyeBallX: -0.28, ParamAngleZ: -5 }
  },
  surprised: {
    expression: "surprised",
    vad: { v: 0, a: 0.85, d: -0.35 },
    attackSpeed: 1.9
  },
  angry: {
    expression: "angry",
    vad: { v: -0.7, a: 0.75, d: 0.65 },
    attackSpeed: 1.4
  },
  sad: {
    expression: "sad",
    vad: { v: -0.65, a: -0.4, d: -0.45 },
    auDelta: { ParamAngleY: -5 },
    attackSpeed: 0.75
  },
  thinking: {
    expression: "thinking",
    vad: { v: 0, a: 0.1, d: 0.2 },
    auDelta: { ParamAngleZ: 5, ParamEyeBallX: 0.25, ParamEyeBallY: 0.18 },
    attackSpeed: 0.9
  },
  // Merge all character-specific tags into global fallback lookup too
  ...pn.kuro,
  ...pn.haruka,
  ...pn.rin
}, Ro = /* @__PURE__ */ new Map();
function Ce(i, t = -1, e = 1) {
  return Math.max(t, Math.min(e, i));
}
function ou(i, t) {
  if (!i) return { ...t };
  if (Array.isArray(i)) {
    const e = Number(i[0]), r = Number(i[1]), n = Number(i[2]);
    return {
      v: Number.isFinite(e) ? Ce(e) : t.v,
      a: Number.isFinite(r) ? Ce(r) : t.a,
      d: Number.isFinite(n) ? Ce(n) : t.d
    };
  }
  if (typeof i == "object") {
    const e = Number(i.v), r = Number(i.a), n = Number(i.d);
    return {
      v: Number.isFinite(e) ? Ce(e) : t.v,
      a: Number.isFinite(r) ? Ce(r) : t.a,
      d: Number.isFinite(n) ? Ce(n) : t.d
    };
  }
  return { ...t };
}
function Bx(i) {
  if (!i || typeof i != "object") return;
  const t = {};
  let e = 0;
  for (const [r, n] of Object.entries(i)) {
    const s = Number(n);
    r && Number.isFinite(s) && (t[r] = s, e += 1);
  }
  return e > 0 ? t : void 0;
}
function Pc(i) {
  if (!i || typeof i != "object" || typeof i.character_id != "string")
    return null;
  const t = i.character_id.trim().toLowerCase();
  if (!t) return null;
  const e = wc[t] ?? tr, r = i.baseline_vad ? ou(i.baseline_vad, e) : void 0, n = r ?? e, s = {};
  if (i.aliases && typeof i.aliases == "object")
    for (const [l, u] of Object.entries(i.aliases)) {
      const c = l.trim().toLowerCase();
      if (c) {
        if (u === null)
          s[c] = null;
        else if (typeof u == "string") {
          const f = u.trim().toLowerCase();
          s[c] = f || null;
        }
      }
    }
  const a = {};
  if (i.recipes && typeof i.recipes == "object")
    for (const [l, u] of Object.entries(i.recipes)) {
      const c = l.trim().toLowerCase();
      if (!c || !u || typeof u != "object") continue;
      const f = typeof u.expression == "string" && u.expression.trim() ? u.expression.trim() : null, p = u.fallback_expression ?? u.fallbackExpression, v = typeof p == "string" && p.trim() ? p.trim() : null, m = typeof u.motion == "string" && u.motion.trim() ? u.motion.trim() : null, d = u.attack_speed ?? u.attackSpeed, x = typeof d == "number" && Number.isFinite(d) && d > 0 ? d : void 0, S = Bx(u.au_delta ?? u.auDelta);
      a[c] = {
        expression: f,
        fallbackExpression: v,
        motion: m,
        vad: ou(u.vad, n),
        attackSpeed: x,
        auDelta: S
      };
    }
  let o;
  i.idle_reset_delay_ms === null ? o = null : typeof i.idle_reset_delay_ms == "number" && Number.isFinite(i.idle_reset_delay_ms) && (o = Math.max(0, i.idle_reset_delay_ms));
  let h;
  return typeof i.motion_cooldown_ms == "number" && Number.isFinite(i.motion_cooldown_ms) && i.motion_cooldown_ms >= 0 && (h = i.motion_cooldown_ms), {
    characterId: t,
    modelId: typeof i.model_id == "string" && i.model_id.trim() ? i.model_id.trim() : void 0,
    baselineVad: r,
    idleResetDelayMs: o,
    motionCooldownMs: h,
    aliases: s,
    recipes: a
  };
}
function Zx(i) {
  const t = Pc(i);
  return t && Ro.set(t.characterId, t), t;
}
function Mc(i, t) {
  if (!i) return;
  const e = i.trim().toLowerCase();
  if (e)
    return (t == null ? void 0 : t.get(e)) ?? Ro.get(e);
}
function Kx() {
  Ro.clear();
}
function vn(i, t) {
  if (!i) return { ...tr };
  const e = i.trim().toLowerCase(), r = Mc(e, t);
  if (r != null && r.baselineVad)
    return { ...r.baselineVad };
  const n = wc[e];
  return n ? { ...n } : { ...tr };
}
function Nx(i, t, e) {
  if (!i && !t) return null;
  const r = /* @__PURE__ */ new Map();
  for (const n of e)
    r.set(n.toLowerCase(), n);
  if (i) {
    const n = r.get(i.toLowerCase());
    if (n !== void 0) return n;
  }
  if (t) {
    const n = r.get(t.toLowerCase());
    if (n !== void 0) return n;
  }
  return null;
}
function dr(i, t, e, r) {
  return {
    tag: i,
    ...t,
    vad: { ...t.vad },
    auDelta: t.auDelta ? { ...t.auDelta } : void 0,
    resolvedExpression: Nx(
      t.expression,
      t.fallbackExpression,
      e
    ),
    matchedVia: r
  };
}
function Ux(i, t, e) {
  if (t == null || !Number.isFinite(t))
    return i;
  const r = Ce(t, 0, 1);
  if (Math.abs(r - 1) < 1e-6)
    return i;
  let n;
  if (i.auDelta) {
    n = {};
    for (const [s, a] of Object.entries(i.auDelta))
      n[s] = a * r;
  }
  return {
    ...i,
    vad: {
      v: Ce(e.v + (i.vad.v - e.v) * r),
      a: Ce(e.a + (i.vad.a - e.a) * r),
      d: Ce(e.d + (i.vad.d - e.d) * r)
    },
    auDelta: n
  };
}
function kx(i, t, e, r = Io, n) {
  const s = (t == null ? void 0 : t.trim().toLowerCase()) ?? "", a = Mc(s, n), o = vn(s, n), h = (p, v) => {
    const m = a == null ? void 0 : a.recipes.neutral;
    return m ? dr(p, m, e, v) : {
      tag: p,
      expression: null,
      resolvedExpression: null,
      vad: o,
      matchedVia: v
    };
  };
  if (!i || !i.trim())
    return h("neutral", "reset");
  const l = i.trim().toLowerCase();
  if (a && Object.prototype.hasOwnProperty.call(a.recipes, l))
    return dr(
      l,
      a.recipes[l],
      e,
      l === "neutral" ? "reset" : "profile"
    );
  const u = s ? pn[s] : void 0;
  if (u && Object.prototype.hasOwnProperty.call(u, l))
    return dr(
      l,
      u[l],
      e,
      l === "neutral" ? "reset" : "character"
    );
  if (Object.prototype.hasOwnProperty.call(hi, l))
    return dr(
      l,
      hi[l],
      e,
      l === "neutral" ? "reset" : "global"
    );
  const c = a ? { ...r, ...a.aliases } : { ...r };
  if (Object.prototype.hasOwnProperty.call(c, l)) {
    const p = c[l];
    if (p === null || p.trim().toLowerCase() === "neutral")
      return h(l, "reset");
    const v = p.trim().toLowerCase();
    if (a && Object.prototype.hasOwnProperty.call(a.recipes, v))
      return dr(
        l,
        a.recipes[v],
        e,
        "alias"
      );
    if (u && Object.prototype.hasOwnProperty.call(u, v))
      return dr(l, u[v], e, "alias");
    if (Object.prototype.hasOwnProperty.call(hi, v))
      return dr(
        l,
        hi[v],
        e,
        "alias"
      );
  }
  const f = Lx(l, e, c);
  if (f.resolved) {
    const p = hi[f.resolved.toLowerCase()] ?? {
      expression: f.resolved,
      vad: o
    };
    return {
      tag: l,
      ...p,
      vad: { ...p.vad },
      auDelta: p.auDelta ? { ...p.auDelta } : void 0,
      resolvedExpression: f.resolved,
      matchedVia: "alias"
    };
  }
  return h(
    l,
    f.matchedVia === "reset" ? "reset" : "fallback"
  );
}
function ke(i, t, e) {
  return Math.max(t, Math.min(e, i));
}
function un(i, t, e, r) {
  const n = 1 - Math.exp(-Math.max(0.1, e) * Math.max(0, r));
  return i + (t - i) * n;
}
class Gx {
  constructor() {
    H(this, "baseline", { ...tr });
    H(this, "currentVad", { ...tr });
    H(this, "targetVad", { ...tr });
    H(this, "currentAu", /* @__PURE__ */ new Map());
    H(this, "targetAu", /* @__PURE__ */ new Map());
    H(this, "activeTag", "neutral");
    H(this, "attackSpeed", 1);
    H(this, "decaying", !1);
    H(this, "decayHalfLifeSec", 35);
    H(this, "manualVad", null);
    H(this, "enabled", !0);
  }
  setBaseline(t) {
    this.baseline = {
      v: ke(t.v, -1, 1),
      a: ke(t.a, -1, 1),
      d: ke(t.d, -1, 1)
    }, this.activeTag === "neutral" && !this.manualVad && (this.targetVad = { ...this.baseline });
  }
  /**
   * Apply a resolved emotion recipe smoothly (with inertia).
   */
  applyRecipe(t) {
    if (this.manualVad = null, this.decaying = !1, this.activeTag = t.tag, this.attackSpeed = t.attackSpeed ?? 1, this.targetVad = {
      v: ke(t.vad.v, -1, 1),
      a: ke(t.vad.a, -1, 1),
      d: ke(t.vad.d, -1, 1)
    }, this.targetAu.clear(), t.auDelta)
      for (const [e, r] of Object.entries(t.auDelta))
        this.targetAu.set(e, r), this.currentAu.has(e) || this.currentAu.set(e, 0);
  }
  /**
   * Begin smooth natural decay back toward the character's neutral baseline.
   * Defaults to a slow conversational afterglow (half-life 35s, ~1.5-2 min full settle).
   */
  beginDecay(t = 35) {
    this.manualVad || (this.decaying = !0, this.decayHalfLifeSec = Math.max(0.5, t), this.targetVad = { ...this.baseline }, this.targetAu.clear());
  }
  /**
   * Allow developer workbench sliders to scrub VAD directly for live demoing.
   */
  setManualVad(t) {
    if (!t) {
      this.manualVad = null, this.activeTag = "neutral", this.beginDecay(1.2);
      return;
    }
    this.decaying = !1, this.activeTag = "manual", this.manualVad = {
      v: ke(t.v, -1, 1),
      a: ke(t.a, -1, 1),
      d: ke(t.d, -1, 1)
    }, this.targetVad = { ...this.manualVad }, this.targetAu.clear();
  }
  getVad() {
    return { ...this.currentVad };
  }
  getActiveTag() {
    return this.activeTag;
  }
  getStatus() {
    const t = Math.abs(this.currentVad.v - this.baseline.v) + Math.abs(this.currentVad.a - this.baseline.a) + Math.abs(this.currentVad.d - this.baseline.d);
    let e = "idle";
    return this.manualVad ? e = "manual" : this.decaying ? (e = t > 0.03 ? "decaying" : "idle", e === "idle" && (this.activeTag = "neutral")) : (this.activeTag !== "neutral" || t > 0.03) && (e = "active"), {
      vad: { ...this.currentVad },
      targetVad: { ...this.targetVad },
      baseline: { ...this.baseline },
      activeTag: this.activeTag,
      phase: e
    };
  }
  reset() {
    this.manualVad = null, this.decaying = !1, this.activeTag = "neutral", this.attackSpeed = 1, this.currentVad = { ...this.baseline }, this.targetVad = { ...this.baseline }, this.currentAu.clear(), this.targetAu.clear();
  }
  /**
   * Advance continuous VAD state and emit subtle additive Cubism parameter offsets.
   */
  update(t, e) {
    if (!this.enabled) return;
    const r = this.decaying ? Math.LN2 / this.decayHalfLifeSec : 4.2 * this.attackSpeed;
    this.currentVad.v = un(this.currentVad.v, this.targetVad.v, r, t), this.currentVad.a = un(this.currentVad.a, this.targetVad.a, r, t), this.currentVad.d = un(this.currentVad.d, this.targetVad.d, r, t);
    for (const [o, h] of Array.from(this.currentAu.entries())) {
      const l = this.targetAu.get(o) ?? 0, u = un(h, l, r, t);
      Math.abs(u) < 1e-3 && l === 0 ? this.currentAu.delete(o) : (this.currentAu.set(o, u), e(o, u));
    }
    const n = this.currentVad.v - this.baseline.v, s = this.currentVad.a - this.baseline.a, a = this.currentVad.d - this.baseline.d;
    (Math.abs(n) > 0.02 || Math.abs(s) > 0.02 || Math.abs(a) > 0.02) && (n > 0 ? (e("ParamMouthForm", n * 0.22), e("ParamEyeLSmile", n * 0.16), e("ParamEyeRSmile", n * 0.16)) : n < 0 && (e("ParamMouthForm", n * 0.25), e("ParamBrowLAngle", n * 0.18), e("ParamBrowRAngle", n * 0.18), e("ParamAngleY", n * 3.5)), e("ParamBrowLY", s * 0.18), e("ParamBrowRY", s * 0.18), e("ParamAngleY", s * 2.5), e("ParamBodyAngleY", a * 2.2), e("ParamAngleY", a * 2), a < -0.25 && e("ParamCheek", (-a - 0.25) * 0.25));
  }
}
function hu(i, t, e) {
  return Math.max(t, Math.min(e, i));
}
class Xx {
  constructor() {
    H(this, "autoBlink", !0);
    H(this, "autoBreath", !0);
    H(this, "microMotion", !0);
    H(this, "elapsedSec", 0);
    H(this, "breathPhase", 0);
    H(this, "nextBlinkAt", 2.8);
    H(this, "blinkPhase", -1);
    // -1 = open, >= 0 = blinking elapsed sec
    H(this, "blinkDuration", 0.17);
    H(this, "pendingDoubleBlink", !1);
    // Micro-saccade state
    H(this, "nextSaccadeAt", 1.8);
    H(this, "saccadeTargetX", 0);
    H(this, "saccadeTargetY", 0);
    H(this, "saccadeX", 0);
    H(this, "saccadeY", 0);
  }
  reset() {
    this.elapsedSec = 0, this.breathPhase = 0, this.blinkPhase = -1, this.pendingDoubleBlink = !1, this.nextBlinkAt = 2 + Math.random() * 2.8, this.nextSaccadeAt = 1.5 + Math.random() * 2.5, this.saccadeTargetX = 0, this.saccadeTargetY = 0, this.saccadeX = 0, this.saccadeY = 0;
  }
  update(t, e, r, n, s, a = tr) {
    if (this.elapsedSec += t, this.autoBreath && !e("ParamBreath")) {
      const o = hu(3.4 - a.a * 1, 2.2, 4.4);
      this.breathPhase += t * Math.PI * 2 / o;
      const h = 0.5 + 0.5 * Math.sin(this.breathPhase);
      r("ParamBreath", h);
    }
    if (this.autoBlink) {
      const o = n ? n("ParamEyeLOpen") : 1, h = n ? n("ParamEyeROpen") : 1, l = o < 0.2 && h < 0.2;
      if (this.blinkPhase < 0)
        this.elapsedSec >= this.nextBlinkAt && (l || o < 0.35 && h < 0.35 ? this.nextBlinkAt = this.elapsedSec + 1.2 : (this.blinkPhase = 0, this.blinkDuration = 0.15 + Math.random() * 0.05));
      else if (l)
        this.blinkPhase = -1, this.pendingDoubleBlink = !1, this.nextBlinkAt = this.elapsedSec + 1.5;
      else {
        this.blinkPhase += t;
        const u = this.blinkDuration / 2;
        let c = 1;
        if (this.blinkPhase < u)
          c = 1 - this.blinkPhase / u;
        else if (this.blinkPhase < this.blinkDuration)
          c = (this.blinkPhase - u) / u;
        else if (c = 1, this.blinkPhase = -1, this.pendingDoubleBlink)
          this.pendingDoubleBlink = !1, this.nextBlinkAt = this.elapsedSec + 0.12;
        else {
          const f = hu(3.2 - a.a * 0.9, 1.8, 4.5);
          this.nextBlinkAt = this.elapsedSec + f + Math.random() * 2.4, this.pendingDoubleBlink = Math.random() < 0.14;
        }
        e("ParamEyeLOpen") || r("ParamEyeLOpen", o * c), e("ParamEyeROpen") || r("ParamEyeROpen", h * c);
      }
    }
    if (this.microMotion && s) {
      this.elapsedSec >= this.nextSaccadeAt && (Math.abs(this.saccadeTargetX) > 0.05 || Math.abs(this.saccadeTargetY) > 0.05 ? (this.saccadeTargetX = 0, this.saccadeTargetY = 0, this.nextSaccadeAt = this.elapsedSec + 2.2 + Math.random() * 3.2) : (this.saccadeTargetX = (Math.random() - 0.5) * 0.34, this.saccadeTargetY = (Math.random() - 0.5) * 0.22, this.nextSaccadeAt = this.elapsedSec + 0.7 + Math.random() * 1.4));
      const o = 1 - Math.exp(-9 * t);
      this.saccadeX += (this.saccadeTargetX - this.saccadeX) * o, this.saccadeY += (this.saccadeTargetY - this.saccadeY) * o, e("ParamEyeBallX") || s("ParamEyeBallX", this.saccadeX), e("ParamEyeBallY") || s("ParamEyeBallY", this.saccadeY);
      const h = 0.85 + (a.a + 1) * 0.25, l = this.elapsedSec;
      e("ParamAngleX") || s("ParamAngleX", Math.sin(l * 0.55) * 1.6 * h), e("ParamAngleY") || s("ParamAngleY", Math.sin(this.breathPhase - 0.4) * 1.1 * h), e("ParamAngleZ") || s("ParamAngleZ", Math.sin(l * 0.42 + 1.2) * 1.4 * h), e("ParamBodyAngleX") || s("ParamBodyAngleX", Math.sin(l * 0.38 + 0.5) * 0.9 * h), e("ParamBodyAngleZ") || s("ParamBodyAngleZ", Math.cos(l * 0.44) * 0.8 * h);
    }
  }
}
class Vx {
  constructor() {
    H(this, "targetValue", 0);
    H(this, "currentValue", 0);
    H(this, "smoothing", 0.35);
  }
  setValue(t) {
    this.targetValue = Math.max(0, Math.min(1, t));
  }
  getValue() {
    return this.currentValue;
  }
  reset() {
    this.targetValue = 0, this.currentValue = 0;
  }
  update(t, e) {
    this.currentValue += (this.targetValue - this.currentValue) * this.smoothing, this.currentValue < 2e-3 && this.targetValue === 0 && (this.currentValue = 0), this.currentValue > 0 && !t("ParamMouthOpenY") && e("ParamMouthOpenY", this.currentValue);
  }
}
function lu(i, t) {
  const e = Math.max(0, Math.min(1, i));
  return t === "linear" ? e : t === "easeInOutSine" ? -(Math.cos(Math.PI * e) - 1) / 2 : 1 - Math.pow(1 - e, 3);
}
class Hx {
  constructor() {
    H(this, "tweens", /* @__PURE__ */ new Map());
    H(this, "manualOverrides", /* @__PURE__ */ new Map());
  }
  setManual(t, e) {
    this.tweens.delete(t), this.manualOverrides.set(t, e);
  }
  clearManual(t) {
    t ? this.manualOverrides.delete(t) : this.manualOverrides.clear();
  }
  hasOverride(t) {
    return this.manualOverrides.has(t) || this.tweens.has(t);
  }
  tweenParameters(t, e, r, n = 300, s = null, a = "easeOutCubic") {
    const o = performance.now();
    for (const h of t)
      this.manualOverrides.delete(h.id), this.tweens.set(h.id, {
        id: h.id,
        startValue: e(h.id),
        targetValue: h.value,
        startTime: o,
        durationMs: Math.max(0, n),
        holdMs: s,
        easing: a,
        defaultValue: r(h.id)
      });
  }
  resetAll() {
    this.tweens.clear(), this.manualOverrides.clear();
  }
  apply(t) {
    const e = performance.now();
    for (const [r, n] of this.manualOverrides.entries())
      t(r, n);
    for (const [r, n] of Array.from(this.tweens.entries()))
      if (n.releasing) {
        const s = e - (n.releaseStartTime ?? e), a = Math.max(250, n.durationMs), o = Math.min(1, s / a), h = lu(o, "easeInOutSine"), l = n.targetValue + (n.defaultValue - n.targetValue) * h;
        t(r, l), o >= 1 && this.tweens.delete(r);
      } else {
        const s = e - n.startTime, a = n.durationMs <= 0 ? 1 : Math.min(1, s / n.durationMs), o = lu(a, n.easing), h = n.startValue + (n.targetValue - n.startValue) * o;
        t(r, h), a >= 1 && n.holdMs !== null && s >= n.durationMs + n.holdMs && (n.releasing = !0, n.releaseStartTime = e);
      }
  }
}
function kr(i, t, e) {
  return Math.max(t, Math.min(e, i));
}
class jx {
  constructor() {
    H(this, "elapsedSec", 0);
    // Real TTS audio level
    H(this, "audioLevel", 0);
    H(this, "lastAudioUpdateSec", -10);
    // No-TTS text-cadence fallback timer
    H(this, "textSpeechRemainingSec", 0);
    H(this, "textSpeechTotalSec", 0);
    H(this, "syntheticMouth", 0);
    // Smoothed speaking energy (0..1) used for head/brow micro-performance
    H(this, "speechEnergy", 0);
    // Thinking state (tool_status start..end)
    H(this, "thinking", !1);
    H(this, "thinkingBlend", 0);
    // Short anticipation impulse on `ttft`
    H(this, "anticipationSec", 0);
  }
  /**
   * Feed real TTS RMS level (0..1) from AudioLipSync.
   */
  setAudioLevel(t) {
    this.audioLevel = kr(t, 0, 1), this.audioLevel > 0.01 && (this.lastAudioUpdateSec = this.elapsedSec);
  }
  /**
   * Trigger or extend text-based speech performance when TTS is disabled or falls back.
   * Follows Nyx `LIVE2D_INTEGRATION.md` Section 5.3 (~95ms per char, capped at 3.0s),
   * or uses explicit `durationMs` when provided.
   */
  triggerTextSpeech(t, e) {
    const r = t.replace(/\s+/g, "").length, n = typeof e == "number" && Number.isFinite(e) && e > 0 ? kr(e / 1e3, 0.25, 15) : kr(r * 0.095, 0.45, 3), s = typeof e == "number" && e > 3500 ? Math.min(n, 15) : 3.5;
    return this.textSpeechRemainingSec = kr(
      Math.max(this.textSpeechRemainingSec * 0.35 + n, n),
      0.25,
      s
    ), this.textSpeechTotalSec = Math.max(this.textSpeechTotalSec, this.textSpeechRemainingSec), Math.round(this.textSpeechRemainingSec * 1e3);
  }
  /**
   * Enter or exit tool-execution thinking micro-motion.
   */
  setThinking(t) {
    this.thinking = t;
  }
  /**
   * Subtle ~0.28s "about to speak" head lift / breath anticipation on `ttft`.
   */
  triggerAnticipation() {
    this.thinking = !1, this.anticipationSec = 0.28;
  }
  /**
   * Immediately stop speech & thinking (e.g. on `error` event).
   */
  stopAll() {
    this.audioLevel = 0, this.textSpeechRemainingSec = 0, this.textSpeechTotalSec = 0, this.syntheticMouth = 0, this.thinking = !1, this.anticipationSec = 0;
  }
  isSpeaking() {
    return this.elapsedSec - this.lastAudioUpdateSec < 0.2 && this.audioLevel > 0.02 || this.textSpeechRemainingSec > 0.02;
  }
  getRemainingTextSpeechMs() {
    return Math.max(0, Math.round(this.textSpeechRemainingSec * 1e3));
  }
  reset() {
    this.elapsedSec = 0, this.lastAudioUpdateSec = -10, this.speechEnergy = 0, this.thinkingBlend = 0, this.stopAll();
  }
  /**
   * Advance speech/thinking performance and emit additive parameter deltas.
   * Returns the synthetic mouth openness (0..1) when in no-TTS fallback mode (or 0 if inactive).
   */
  update(t, e, r) {
    this.elapsedSec += t;
    const n = this.elapsedSec - this.lastAudioUpdateSec < 0.25 && this.audioLevel > 0.01;
    let s = 0;
    if (this.textSpeechRemainingSec > 0 && (this.textSpeechRemainingSec = Math.max(0, this.textSpeechRemainingSec - t), !n)) {
      const u = kr(this.textSpeechRemainingSec / 0.18, 0, 1), c = this.elapsedSec, f = 0.45 + 0.32 * Math.sin(c * 14.5) + 0.23 * Math.sin(c * 23.1 + 1.1) * Math.cos(c * 4.2), p = Math.sin(c * 3.1 + 0.4) > -0.78 ? 1 : 0.15;
      s = kr(f * p * 0.72 * u, 0, 0.85);
    }
    const a = 1 - Math.exp(-18 * t);
    this.syntheticMouth += (s - this.syntheticMouth) * a, this.syntheticMouth < 4e-3 && s === 0 && (this.syntheticMouth = 0);
    const o = n ? this.audioLevel : this.syntheticMouth, h = 1 - Math.exp(-(o > this.speechEnergy ? 10 : 5) * t);
    if (this.speechEnergy += (o - this.speechEnergy) * h, this.speechEnergy > 0.015) {
      const u = 0.75 + (e.a + 1) * 0.35, c = this.speechEnergy * u, f = this.elapsedSec;
      r("ParamAngleY", Math.sin(f * 5.2) * 2.4 * c + c * 1.4), r("ParamAngleX", Math.sin(f * 2.1 + 0.7) * 2.8 * c), r("ParamAngleZ", Math.cos(f * 2.6) * 2.2 * c), r("ParamBodyAngleZ", Math.sin(f * 1.8) * 1.2 * c), r("ParamBrowLY", c * 0.14), r("ParamBrowRY", c * 0.14);
    }
    const l = this.thinking ? 1 : 0;
    if (this.thinkingBlend += (l - this.thinkingBlend) * (1 - Math.exp(-4.5 * t)), this.thinkingBlend > 0.01) {
      const u = this.elapsedSec, c = this.thinkingBlend;
      r("ParamAngleZ", (4.5 + Math.sin(u * 1.1) * 1.5) * c), r("ParamAngleY", (-2 + Math.cos(u * 0.9) * 1.2) * c), r("ParamEyeBallX", (0.28 + Math.sin(u * 0.8) * 0.12) * c), r("ParamEyeBallY", 0.2 * c);
    }
    if (this.anticipationSec > 0) {
      this.anticipationSec = Math.max(0, this.anticipationSec - t);
      const u = Math.sin(this.anticipationSec / 0.28 * Math.PI);
      r("ParamAngleY", u * 2.6), r("ParamBrowLY", u * 0.12), r("ParamBrowRY", u * 0.12);
    }
    return n ? 0 : this.syntheticMouth;
  }
}
Co.registerTicker(Ut);
it.MIPMAP_TEXTURES = ee.ON;
it.SCALE_MODE = ae.LINEAR;
it.ANISOTROPIC_LEVEL = 4;
class zx {
  constructor(t, e = {}, r = {}) {
    H(this, "app");
    H(this, "container");
    H(this, "model", null);
    H(this, "savedPhysics", null);
    H(this, "tweener", new Hx());
    H(this, "idle", new Xx());
    H(this, "lipsync", new Vx());
    H(this, "emotionEngine", new Gx());
    H(this, "speech", new jx());
    H(this, "currentModelSummary", null);
    H(this, "cdiNameMap", /* @__PURE__ */ new Map());
    H(this, "boundParamMap", /* @__PURE__ */ new Map());
    H(this, "paramBounds", /* @__PURE__ */ new Map());
    H(this, "state", {
      modelId: null,
      expression: null,
      physicsEnabled: !0,
      wind: { x: 0, y: 0 },
      lipsync: 0,
      autoBlink: !0,
      autoBreath: !0,
      mouseFollow: !0
    });
    H(this, "isDragging", !1);
    H(this, "dragStart", { x: 0, y: 0 });
    H(this, "modelStart", { x: 0, y: 0 });
    H(this, "userScale", 1);
    // 人物頭部核心五官相對於 .moc3 畫布中心的水平／垂直偏移比例（所有構圖一律以頭部中心當 X 中軸）
    H(this, "headCenterOffsetRatioX", 0);
    H(this, "headCenterOffsetRatioY", -0.31);
    H(this, "headBiasX", -0.122);
    H(this, "resizeObserver");
    H(this, "callbacks");
    H(this, "options");
    H(this, "windowPointerMoveHandler", null);
    H(this, "docMouseLeaveHandler", null);
    H(this, "windowBlurHandler", null);
    H(this, "windowMouseOutHandler", null);
    // 多指觸控與點擊保留狀態
    H(this, "activePointers", /* @__PURE__ */ new Map());
    H(this, "hadMultiTouch", !1);
    H(this, "pinchStartDist", 0);
    H(this, "pinchStartScale", 1);
    H(this, "pinchStartMid", { x: 0, y: 0 });
    H(this, "pinchStartModel", { x: 0, y: 0 });
    this.container = t, this.callbacks = e, this.options = {
      schemaApiBase: r.schemaApiBase === void 0 ? "/api/live2d" : r.schemaApiBase,
      allowDragAndZoom: r.allowDragAndZoom ?? !0,
      globalMouseFollow: r.globalMouseFollow ?? !1,
      detectBoundParams: r.detectBoundParams ?? !0
    };
    const n = Math.min(Math.max(window.devicePixelRatio || 1, 2), 2);
    this.app = new hc({
      resizeTo: t,
      backgroundAlpha: 0,
      antialias: !0,
      autoDensity: !0,
      resolution: n,
      powerPreference: "high-performance"
    }), this.app.view.style.width = "100%", this.app.view.style.height = "100%", this.app.view.style.display = "block", this.app.view.style.touchAction = "none", t.appendChild(this.app.view), this.bindInteractions(), this.resizeObserver = new ResizeObserver(() => {
      this.app.resize(), this.model && this.fitModelToCanvas(!0);
    }), this.resizeObserver.observe(t);
  }
  getHeadScreenCenter() {
    if (!this.model)
      return {
        x: (this.container.clientWidth || 800) / 2,
        y: (this.container.clientHeight || 600) * 0.35
      };
    const t = this.model.internalModel.width || 1e3, e = this.model.internalModel.height || 1e3, r = t * Math.abs(this.model.scale.x || 1), n = e * Math.abs(this.model.scale.y || 1), s = this.headCenterOffsetRatioX + this.headBiasX;
    return {
      x: this.model.x + s * r,
      y: this.model.y + this.headCenterOffsetRatioY * n
    };
  }
  /**
   * 計算「頭的中心點」相對於模型畫布中心的 X/Y 偏移比：
   * 優先鎖定臉部核心五官 Drawable（排除不對稱雙馬尾／頭飾／手臂），
   * 若模型未命名 Drawable 則退回最上方 10%~26% 頭部高度帶之第 30~70 百分位均值。
   */
  computeHeadCenterMetrics() {
    if (!this.model) return { ratioX: 0, ratioY: -0.31 };
    try {
      const t = this.model.internalModel.coreModel, e = t && typeof t.getModel == "function" ? t.getModel() : null, r = e == null ? void 0 : e.drawables, n = e == null ? void 0 : e.canvasinfo;
      if (!r || !n || !n.CanvasWidth || !n.PixelsPerUnit)
        return { ratioX: 0, ratioY: -0.31 };
      const s = r.count || 0, a = r.ids || [], o = r.opacities, h = r.vertexPositions, l = Number(n.PixelsPerUnit) || 1, u = Number(n.CanvasWidth) / l, c = Number(n.CanvasHeight) / l, f = (Number(n.CanvasWidth) * 0.5 - Number(n.CanvasOriginX)) / l, p = (Number(n.CanvasOriginY) - Number(n.CanvasHeight) * 0.5) / l, v = /(eye|pupil|iris|brow|nose|mouth|lip|face|cheek|kao)/i, m = /(hair|tail|ribbon|horn|ear|bow|bg|shadow|body|arm|hand|cloth|skirt|leg|neck)/i;
      let d = 1 / 0, x = -1 / 0, S = 1 / 0, C = -1 / 0, D = 0;
      for (let U = 0; U < s; U++) {
        if (((o == null ? void 0 : o[U]) ?? 0) <= 0.05) continue;
        const N = String(a[U] || "");
        if (!v.test(N) || m.test(N)) continue;
        const G = h == null ? void 0 : h[U];
        if (!(!G || G.length < 2)) {
          D++;
          for (let z = 0; z + 1 < G.length; z += 2) {
            const X = G[z], T = G[z + 1];
            X < d && (d = X), X > x && (x = X), T < S && (S = T), T > C && (C = T);
          }
        }
      }
      if (D >= 2 && Number.isFinite(d) && Number.isFinite(x)) {
        const U = (d + x) * 0.5, N = (S + C) * 0.5, G = (U - f) / u, z = -(N - p) / c;
        return {
          ratioX: Number.isFinite(G) ? Math.max(-0.25, Math.min(0.25, G)) : 0,
          ratioY: Number.isFinite(z) ? Math.max(-0.48, Math.min(0.1, z)) : -0.31
        };
      }
      let y = 1 / 0, b = -1 / 0;
      for (let U = 0; U < s; U++) {
        if (((o == null ? void 0 : o[U]) ?? 0) <= 0.05) continue;
        const N = h == null ? void 0 : h[U];
        if (N)
          for (let G = 1; G < N.length; G += 2) {
            const z = N[G];
            z < y && (y = z), z > b && (b = z);
          }
      }
      if (!Number.isFinite(y) || !Number.isFinite(b) || b <= y)
        return { ratioX: 0, ratioY: -0.31 };
      const g = b - y, B = b - g * 0.1, R = b - g * 0.26, L = [];
      for (let U = 0; U < s; U++) {
        if (((o == null ? void 0 : o[U]) ?? 0) <= 0.05) continue;
        const N = h == null ? void 0 : h[U];
        if (N)
          for (let G = 0; G + 1 < N.length; G += 2) {
            const z = N[G], X = N[G + 1];
            X <= B && X >= R && L.push(z);
          }
      }
      if (L.length > 0) {
        L.sort((P, O) => P - O);
        const U = Math.floor(L.length * 0.3), N = Math.max(U + 1, Math.floor(L.length * 0.7));
        let G = 0;
        for (let P = U; P < N; P++) G += L[P];
        const z = G / (N - U), X = (B + R) * 0.5, T = (z - f) / u, M = -(X - p) / c;
        return {
          ratioX: Number.isFinite(T) ? Math.max(-0.25, Math.min(0.25, T)) : 0,
          ratioY: Number.isFinite(M) ? Math.max(-0.48, Math.min(0.1, M)) : -0.31
        };
      }
    } catch {
    }
    return { ratioX: 0, ratioY: -0.31 };
  }
  focusFromClientPoint(t, e) {
    if (!this.model || !this.state.mouseFollow) return;
    const r = this.app.view.getBoundingClientRect(), n = t - r.left, s = e - r.top, a = this.getHeadScreenCenter(), o = Math.max(200, r.width * 0.65), h = Math.max(200, r.height * 0.55), l = Math.max(-1, Math.min(1, (n - a.x) / o)), u = Math.max(-1, Math.min(1, -(s - a.y) / h));
    this.model.internalModel.focusController.focus(l, u, !1);
  }
  resetGazeSmooth() {
    this.model && this.model.internalModel.focusController.focus(0, 0, !1);
  }
  bindInteractions() {
    const t = this.app.view, e = 8, r = 350, n = () => {
      const a = Array.from(this.activePointers.values()).filter(
        (l) => l.pointerType === "touch"
      );
      if (a.length < 2) return null;
      const [o, h] = a;
      return {
        dist: Math.hypot(h.x - o.x, h.y - o.y),
        midX: (o.x + h.x) / 2,
        midY: (o.y + h.y) / 2
      };
    };
    t.addEventListener("pointerdown", (a) => {
      if (this.model && !(a.pointerType === "mouse" && a.button !== 0)) {
        this.activePointers.set(a.pointerId, {
          pointerType: a.pointerType,
          x: a.clientX,
          y: a.clientY,
          startX: a.clientX,
          startY: a.clientY,
          startTime: performance.now(),
          moved: !1
        });
        try {
          t.setPointerCapture(a.pointerId);
        } catch {
        }
        if (a.pointerType === "touch") {
          const o = Array.from(this.activePointers.values()).filter(
            (h) => h.pointerType === "touch"
          ).length;
          if (o === 1)
            this.hadMultiTouch = !1;
          else if (o >= 2 && this.options.allowDragAndZoom) {
            this.hadMultiTouch = !0;
            const h = n();
            h && (this.pinchStartDist = Math.max(10, h.dist), this.pinchStartScale = this.userScale, this.pinchStartMid = { x: h.midX, y: h.midY }, this.pinchStartModel = { x: this.model.x, y: this.model.y });
          }
        } else this.options.allowDragAndZoom && (this.isDragging = !1, this.dragStart = { x: a.clientX, y: a.clientY }, this.modelStart = { x: this.model.x, y: this.model.y });
      }
    }), t.addEventListener("pointermove", (a) => {
      const o = this.activePointers.get(a.pointerId);
      if (o && (o.x = a.clientX, o.y = a.clientY, Math.hypot(a.clientX - o.startX, a.clientY - o.startY) >= e && (o.moved = !0)), a.pointerType === "touch") {
        if (!this.model || !o) return;
        const h = Array.from(this.activePointers.values()).filter(
          (l) => l.pointerType === "touch"
        ).length;
        if (h >= 2 && this.options.allowDragAndZoom) {
          const l = n();
          if (l && this.pinchStartDist > 0) {
            const u = l.dist / this.pinchStartDist;
            this.userScale = Math.max(0.25, Math.min(4, this.pinchStartScale * u)), this.applyModelScale(), this.model.x = this.pinchStartModel.x + (l.midX - this.pinchStartMid.x), this.model.y = this.pinchStartModel.y + (l.midY - this.pinchStartMid.y);
          }
        } else h === 1 && !this.hadMultiTouch && o.moved && this.focusFromClientPoint(a.clientX, a.clientY);
        return;
      }
      o && this.options.allowDragAndZoom && this.model && (!this.isDragging && o.moved && (this.isDragging = !0), this.isDragging && (this.model.x = this.modelStart.x + (a.clientX - this.dragStart.x), this.model.y = this.modelStart.y + (a.clientY - this.dragStart.y))), this.options.globalMouseFollow || this.focusFromClientPoint(a.clientX, a.clientY);
    });
    const s = (a, o) => {
      var l, u;
      const h = this.activePointers.get(a.pointerId);
      if (this.activePointers.delete(a.pointerId), h) {
        const c = performance.now() - h.startTime;
        if (!o && !h.moved && !this.hadMultiTouch && c <= r) {
          const p = t.getBoundingClientRect();
          (u = (l = this.callbacks).onTap) == null || u.call(l, {
            x: a.clientX - p.left,
            y: a.clientY - p.top,
            clientX: a.clientX,
            clientY: a.clientY,
            pointerType: a.pointerType
          });
        }
      }
      a.pointerType === "touch" ? Array.from(this.activePointers.values()).filter(
        (f) => f.pointerType === "touch"
      ).length === 0 && (h != null && h.moved && !this.hadMultiTouch && this.resetGazeSmooth(), this.hadMultiTouch = !1) : this.isDragging = !1;
    };
    t.addEventListener("pointerup", (a) => s(a, !1)), t.addEventListener("pointercancel", (a) => s(a, !0)), this.options.allowDragAndZoom && t.addEventListener(
      "wheel",
      (a) => {
        if (!this.model) return;
        a.preventDefault();
        const o = a.deltaY < 0 ? 1.08 : 0.92;
        this.userScale = Math.max(0.25, Math.min(4, this.userScale * o)), this.applyModelScale();
      },
      { passive: !1 }
    ), this.options.globalMouseFollow && (this.windowPointerMoveHandler = (a) => {
      a.pointerType !== "touch" && this.focusFromClientPoint(a.clientX, a.clientY);
    }, window.addEventListener("pointermove", this.windowPointerMoveHandler, { passive: !0 })), this.docMouseLeaveHandler = () => this.resetGazeSmooth(), this.windowBlurHandler = () => this.resetGazeSmooth(), this.windowMouseOutHandler = (a) => {
      a.relatedTarget || this.resetGazeSmooth();
    }, document.addEventListener("mouseleave", this.docMouseLeaveHandler), window.addEventListener("blur", this.windowBlurHandler), window.addEventListener("mouseout", this.windowMouseOutHandler);
  }
  isLayoutStacked() {
    if (typeof window > "u") return !1;
    const t = this.container.closest(".workspace-split");
    if (t) {
      const e = window.getComputedStyle(t).flexDirection;
      return e === "column" || e === "column-reverse";
    }
    return window.innerWidth <= 767;
  }
  computeResponsiveFraming() {
    var p, v;
    const t = this.container.clientWidth || 800, e = this.container.clientHeight || 600, r = ((p = this.model) == null ? void 0 : p.internalModel.width) || 1e3, n = ((v = this.model) == null ? void 0 : v.internalModel.height) || 1e3, s = r / n > 0.7 ? n * 0.58 : r, a = e / Math.max(1, t);
    let o;
    this.isLayoutStacked() ? o = { scaleW: 2.9, scaleH: 4.1, topRatio: -0.01, anchorCoeff: 0.4 } : a > 2 ? o = { scaleW: 1.24, scaleH: 1.16, topRatio: 0.03, anchorCoeff: 0.405 } : o = { scaleW: 2.28, scaleH: 2.15, topRatio: 0.01, anchorCoeff: 0.398 };
    const h = t * o.scaleW / s, l = e * o.scaleH / n, u = Math.min(h, l), c = n * u * this.userScale, f = e * o.topRatio + c * o.anchorCoeff;
    return { baseScale: u, anchorY: f };
  }
  fitModelToCanvas(t = !0) {
    if (!this.model) return;
    const e = this.container.clientWidth || 800, r = this.model.internalModel.width || 1e3, { baseScale: n, anchorY: s } = this.computeResponsiveFraming(), a = n * this.userScale;
    if (this.model.anchor.set(0.5, 0.5), this.model.scale.set(a), t) {
      const o = r * a, h = this.headCenterOffsetRatioX + this.headBiasX;
      this.model.x = e / 2 - h * o, this.model.y = s;
    }
  }
  applyModelScale() {
    if (!this.model) return;
    const { baseScale: t } = this.computeResponsiveFraming();
    this.model.scale.set(t * this.userScale);
  }
  resize() {
    this.app.resize(), this.model && this.fitModelToCanvas(!0);
  }
  resetView() {
    this.userScale = 1, this.fitModelToCanvas(!0);
  }
  async loadModel(t, e = !1) {
    var u, c, f, p, v;
    if (!window.Live2DCubismCore) {
      const m = "Live2DCubismCore 尚未載入。請確認網路連線或將 live2dcubismcore.min.js 放入 frontend/public/lib/。";
      throw (c = (u = this.callbacks).onError) == null || c.call(u, m), new Error(m);
    }
    const r = e ? `${t.modelUrl}?t=${Date.now()}` : t.modelUrl;
    if (this.cdiNameMap.clear(), this.options.schemaApiBase) {
      const m = this.options.schemaApiBase.replace(/\/$/, "");
      try {
        const d = await fetch(`${m}/models/${encodeURIComponent(t.id)}/schema`);
        if (d.ok) {
          const x = await d.json();
          for (const S of x.parameters || [])
            this.cdiNameMap.set(S.id, { name: S.name || S.id, groupId: S.groupId || "" });
        }
      } catch {
      }
    }
    this.model && (this.app.stage.removeChild(this.model), this.model.destroy({ children: !0 }), this.model = null, this.savedPhysics = null), this.tweener.resetAll(), this.idle.reset(), this.lipsync.reset(), this.emotionEngine.reset(), this.speech.reset(), this.paramBounds.clear();
    const n = await Co.from(r, {
      autoInteract: !1
    }), s = n.textures;
    if (Array.isArray(s))
      for (const m of s)
        m != null && m.baseTexture && (m.baseTexture.mipmap = ee.ON, m.baseTexture.scaleMode = ae.LINEAR, m.baseTexture.anisotropicLevel = 4, m.baseTexture.update());
    this.model = n, this.currentModelSummary = t, this.userScale = 1;
    const a = n.internalModel;
    "eyeBlink" in a && (a.eyeBlink = void 0), this.savedPhysics = a.physics ?? null, this.applyPhysicsState();
    const o = a.coreModel && typeof a.coreModel.getModel == "function" ? (f = a.coreModel.getModel()) == null ? void 0 : f.parameters : null;
    if (o != null && o.ids) {
      const m = o.ids, d = o.minimumValues, x = o.maximumValues;
      for (let S = 0; S < m.length; S++)
        this.paramBounds.set(m[S], {
          min: Number.isFinite(d == null ? void 0 : d[S]) ? d[S] : -30,
          max: Number.isFinite(x == null ? void 0 : x[S]) ? x[S] : 30
        });
    }
    a.on("beforeModelUpdate", () => {
      const m = a.coreModel;
      if (!m) return;
      const d = Math.min(0.1, (this.app.ticker.deltaMS || 16.67) / 1e3), x = (g) => this.tweener.hasOverride(g), S = (g, B) => {
        try {
          m.setParameterValueById(g, B);
        } catch {
        }
      }, C = (g) => {
        try {
          return Number(m.getParameterValueById(g)) || 0;
        } catch {
          return 0;
        }
      }, D = (g, B) => {
        if (!B || x(g)) return;
        const R = this.paramBounds.get(g);
        if (!R) return;
        const L = C(g), U = Math.max(R.min, Math.min(R.max, L + B));
        S(g, U);
      };
      this.emotionEngine.update(d, D);
      const y = this.emotionEngine.getVad();
      this.idle.update(d, x, S, C, D, y);
      const b = this.speech.update(d, y, D);
      if (this.lipsync.update(x, S), b > 0 && !x("ParamMouthOpenY")) {
        const g = C("ParamMouthOpenY");
        S("ParamMouthOpenY", Math.max(g, b));
      }
      this.tweener.apply(S);
    }), this.app.stage.addChild(n);
    const h = this.computeHeadCenterMetrics();
    this.headCenterOffsetRatioX = h.ratioX, this.headCenterOffsetRatioY = h.ratioY, this.fitModelToCanvas(!0), this.state.modelId = t.id, this.state.expression = null, this.options.detectBoundParams ? this.detectBoundParameters() : this.boundParamMap.clear();
    const l = this.getParameters();
    (v = (p = this.callbacks).onModelLoaded) == null || v.call(p, t.id, l), this.emitState();
  }
  /**
   * Load a Live2D model directly from a `.model3.json` URL without needing a backend catalog.
   */
  async loadModelUrl(t, e, r = !1) {
    const s = t.split("?")[0].split("/").filter(Boolean), a = e || (s.length >= 2 ? s[s.length - 2] : s[s.length - 1] || "default"), o = {
      id: a,
      name: a,
      modelUrl: t,
      hasPhysics: !0,
      expressions: [],
      motions: []
    };
    await this.loadModel(o, r);
  }
  /**
   * List expression names actually loaded from the model's `.model3.json`.
   */
  getAvailableExpressions() {
    if (!this.model) return [];
    const t = this.model.internalModel.motionManager.expressionManager;
    if (!(t != null && t.definitions)) return [];
    const e = [];
    for (const r of t.definitions) {
      const n = (r == null ? void 0 : r.Name) ?? (r == null ? void 0 : r.name);
      typeof n == "string" && n && e.push(n);
    }
    return e;
  }
  /**
   * List motion references actually loaded from the model's `.model3.json`.
   */
  getAvailableMotions() {
    if (!this.model) return [];
    const t = this.model.internalModel.motionManager.definitions;
    if (!t) return [];
    const e = [];
    for (const [r, n] of Object.entries(t))
      Array.isArray(n) && n.forEach((s, a) => {
        const o = (s == null ? void 0 : s.File) ?? (s == null ? void 0 : s.file) ?? "", h = o ? o.split("/").pop().replace(/\.motion3\.json$/i, "").replace(/\.json$/i, "") : `${r}_${a}`;
        e.push({
          group: r,
          index: a,
          name: (s == null ? void 0 : s.Name) || h,
          file: o
        });
      });
    return e;
  }
  detectBoundParameters() {
    if (this.boundParamMap.clear(), !this.model) return;
    const t = this.model.internalModel.coreModel, e = t && typeof t.getModel == "function" ? t.getModel() : null, r = e == null ? void 0 : e.parameters, n = e == null ? void 0 : e.drawables;
    if (!t || !r || !n) return;
    const s = r.ids || [], a = r.minimumValues, o = r.maximumValues, h = r.defaultValues, l = r.values;
    if (!s.length || !l || !h) return;
    const u = new Float32Array(l);
    for (let m = 0; m < s.length; m++)
      l[m] = h[m];
    t.update();
    const c = n.count, f = [];
    for (let m = 0; m < c; m++)
      f.push(new Float32Array(n.vertexPositions[m]));
    const p = new Float32Array(n.opacities), v = () => {
      for (let d = 0; d < c; d++) {
        if (Math.abs(n.opacities[d] - p[d]) > 1e-4)
          return !0;
        const x = n.vertexPositions[d], S = f[d];
        for (let C = 0; C < x.length; C++)
          if (Math.abs(x[C] - S[C]) > 1e-4)
            return !0;
      }
      return !1;
    };
    for (let m = 0; m < s.length; m++) {
      let d = !1;
      Math.abs(a[m] - h[m]) > 1e-5 && (l[m] = a[m], t.update(), d = v()), !d && Math.abs(o[m] - h[m]) > 1e-5 && (l[m] = o[m], t.update(), d = v()), l[m] = h[m], this.boundParamMap.set(s[m], d);
    }
    for (let m = 0; m < s.length; m++)
      l[m] = u[m];
    t.update();
  }
  async reloadCurrentModel() {
    this.currentModelSummary && await this.loadModel(this.currentModelSummary, !0);
  }
  getParameters() {
    if (!this.model) return [];
    const t = this.model.internalModel.coreModel, e = t && typeof t.getModel == "function" ? t.getModel() : null, r = e == null ? void 0 : e.parameters;
    if (!r) return [];
    const n = r.ids || [], s = r.minimumValues || new Float32Array(), a = r.maximumValues || new Float32Array(), o = r.defaultValues || new Float32Array(), h = r.values || new Float32Array();
    return n.map((l, u) => {
      const c = this.cdiNameMap.get(l);
      return {
        id: l,
        name: (c == null ? void 0 : c.name) || l,
        groupId: (c == null ? void 0 : c.groupId) || "",
        min: Number.isFinite(s[u]) ? s[u] : -1,
        max: Number.isFinite(a[u]) ? a[u] : 1,
        default: Number.isFinite(o[u]) ? o[u] : 0,
        value: Number.isFinite(h[u]) ? h[u] : 0,
        isBound: this.boundParamMap.has(l) ? this.boundParamMap.get(l) : void 0
      };
    });
  }
  getParameterValue(t) {
    if (!this.model) return 0;
    const e = this.model.internalModel.coreModel;
    if (!e) return 0;
    try {
      return Number(e.getParameterValueById(t)) || 0;
    } catch {
      return 0;
    }
  }
  getParameterDefault(t) {
    const e = this.getParameters().find((r) => r.id === t);
    return e ? e.default : 0;
  }
  setManualParameter(t, e) {
    this.tweener.setManual(t, e);
  }
  setParameters(t) {
    this.tweener.tweenParameters(
      t.parameters,
      (e) => this.getParameterValue(e),
      (e) => this.getParameterDefault(e),
      t.durationMs ?? 300,
      t.holdMs ?? null,
      t.easing ?? "easeOutCubic"
    );
  }
  resetParameters() {
    if (this.tweener.resetAll(), !this.model) return;
    const t = this.model.internalModel.coreModel;
    if (t)
      for (const e of this.getParameters())
        try {
          t.setParameterValueById(e.id, e.default);
        } catch {
        }
  }
  async setExpression(t) {
    if (!this.model) return;
    const e = this.model.internalModel.motionManager.expressionManager;
    if (!e) return;
    if (!t) {
      e.resetExpression(), this.state.expression = null, this.emitState();
      return;
    }
    await this.model.expression(t) && (this.state.expression = t, this.emitState());
  }
  async playMotion(t, e = 0, r = 2) {
    return this.model ? this.model.motion(t, e, r) : !1;
  }
  setPhysics(t, e) {
    this.state.physicsEnabled = t, e && (this.state.wind = { x: e.x, y: e.y }), this.applyPhysicsState(), this.emitState();
  }
  applyPhysicsState() {
    if (!this.model) return;
    const t = this.model.internalModel;
    if (this.savedPhysics)
      if (this.state.physicsEnabled) {
        t.physics = this.savedPhysics;
        const e = this.savedPhysics;
        e._options && e._options.wind ? (e._options.wind.x = this.state.wind.x, e._options.wind.y = this.state.wind.y) : e.options && e.options.wind && (e.options.wind.x = this.state.wind.x, e.options.wind.y = this.state.wind.y);
      } else
        t.physics = void 0;
  }
  setLipSync(t) {
    const e = Number.isFinite(t) ? Math.max(0, Math.min(1, t)) : 0, r = this.state.lipsync;
    this.state.lipsync = e, this.lipsync.setValue(e), this.speech.setAudioLevel(e), (Math.abs(e - r) >= 0.01 || e === 0 && r !== 0) && this.emitState();
  }
  setEmotionBaseline(t) {
    this.emotionEngine.setBaseline(t);
  }
  async applyEmotionRecipe(t) {
    this.emotionEngine.applyRecipe(t), await this.setExpression(t.resolvedExpression);
  }
  applyEmotionLayerOnly(t) {
    this.emotionEngine.applyRecipe(t);
  }
  beginEmotionDecay(t = 35) {
    this.emotionEngine.beginDecay(t);
  }
  setManualVad(t) {
    this.emotionEngine.setManualVad(t);
  }
  getVad() {
    return this.emotionEngine.getVad();
  }
  getEmotionStatus() {
    return this.emotionEngine.getStatus();
  }
  setEmotionEngineEnabled(t) {
    this.emotionEngine.enabled = t;
  }
  setIdleMicroMotion(t) {
    this.idle.microMotion = t;
  }
  triggerTextSpeech(t, e) {
    return this.speech.triggerTextSpeech(t, e);
  }
  setThinking(t) {
    this.speech.setThinking(t);
  }
  triggerAnticipation() {
    this.speech.triggerAnticipation();
  }
  stopSpeechPerformance() {
    this.speech.stopAll(), this.lipsync.setValue(0), this.state.lipsync !== 0 && (this.state.lipsync = 0, this.emitState());
  }
  getRemainingTextSpeechMs() {
    return this.speech.getRemainingTextSpeechMs();
  }
  setAutoBlink(t) {
    this.state.autoBlink = t, this.idle.autoBlink = t, this.emitState();
  }
  setAutoBreath(t) {
    this.state.autoBreath = t, this.idle.autoBreath = t, this.emitState();
  }
  setMouseFollow(t) {
    this.state.mouseFollow = t, !t && this.model && this.model.internalModel.focusController.focus(0, 0), this.emitState();
  }
  getState() {
    return { ...this.state, wind: { ...this.state.wind } };
  }
  emitState() {
    var t, e;
    (e = (t = this.callbacks).onStateChange) == null || e.call(t, this.getState());
  }
  destroy() {
    this.windowPointerMoveHandler && (window.removeEventListener("pointermove", this.windowPointerMoveHandler), this.windowPointerMoveHandler = null), this.docMouseLeaveHandler && (document.removeEventListener("mouseleave", this.docMouseLeaveHandler), this.docMouseLeaveHandler = null), this.windowBlurHandler && (window.removeEventListener("blur", this.windowBlurHandler), this.windowBlurHandler = null), this.windowMouseOutHandler && (window.removeEventListener("mouseout", this.windowMouseOutHandler), this.windowMouseOutHandler = null), this.activePointers.clear(), this.resizeObserver.disconnect(), this.model && this.model.destroy({ children: !0 }), this.app.destroy(!0, { children: !0 });
  }
}
class Yx {
  constructor(t) {
    H(this, "ws", null);
    H(this, "reconnectTimer", null);
    H(this, "destroyed", !1);
    H(this, "options");
    this.options = t;
  }
  connect() {
    if (this.destroyed || this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING))
      return;
    const t = new WebSocket(this.options.wsUrl);
    this.ws = t, t.onopen = () => {
      var r, n;
      (n = (r = this.options).onConnectionChange) == null || n.call(r, !0);
      const e = this.options.engine.getState();
      e.modelId && this.reportViewerReady(e.modelId, this.options.engine.getParameters());
    }, t.onclose = () => {
      var e, r;
      (r = (e = this.options).onConnectionChange) == null || r.call(e, !1), this.destroyed || (this.reconnectTimer = window.setTimeout(() => this.connect(), 2e3));
    }, t.onerror = () => {
      t.close();
    }, t.onmessage = async (e) => {
      try {
        const r = JSON.parse(e.data);
        await this.handleCommand(r);
      } catch (r) {
        console.error("ControlClient failed to handle message:", r);
      }
    };
  }
  async handleCommand(t) {
    var n, s;
    const { engine: e } = this.options, r = t.payload || {};
    switch (t.type) {
      case "load_model": {
        const a = String(r.modelId || ""), o = await this.options.resolveModel(a);
        o && await e.loadModel(o, !0);
        break;
      }
      case "reload_model": {
        const a = r.modelId ? String(r.modelId) : e.getState().modelId, o = e.getState().modelId;
        if (a && a === o) {
          const h = await this.options.resolveModel(a);
          h ? await e.loadModel(h, !0) : await e.reloadCurrentModel(), (s = (n = this.options).onHotReload) == null || s.call(n, a, r.changedFiles);
        }
        break;
      }
      case "set_expression": {
        const a = r.name === null || r.name === void 0 ? null : String(r.name);
        await e.setExpression(a);
        break;
      }
      case "play_motion": {
        const a = String(r.group || "Idle"), o = Number(r.index ?? 0), h = Number(r.priority ?? 2);
        await e.playMotion(a, o, h);
        break;
      }
      case "set_parameters": {
        e.setParameters(r);
        break;
      }
      case "reset_parameters": {
        e.resetParameters();
        break;
      }
      case "set_physics": {
        const a = r.enabled !== void 0 ? !!r.enabled : !0, o = r.wind;
        e.setPhysics(a, o);
        break;
      }
      case "set_lipsync": {
        e.setLipSync(Number(r.value ?? 0));
        break;
      }
    }
  }
  reportViewerReady(t, e) {
    this.send({
      type: "viewer_ready",
      payload: {
        ...this.options.engine.getState(),
        modelId: t,
        parameters: e.map((r) => ({
          id: r.id,
          min: r.min,
          max: r.max,
          default: r.default,
          value: r.value,
          isBound: r.isBound
        }))
      }
    });
  }
  reportState(t) {
    this.send({
      type: "state_update",
      payload: { ...t }
    });
  }
  send(t) {
    this.ws && this.ws.readyState === WebSocket.OPEN && this.ws.send(JSON.stringify(t));
  }
  destroy() {
    var t;
    this.destroyed = !0, this.reconnectTimer !== null && clearTimeout(this.reconnectTimer), (t = this.ws) == null || t.close();
  }
}
class Wx {
  constructor(t, e = {}) {
    H(this, "onLevel");
    H(this, "options");
    H(this, "audioCtx", null);
    H(this, "ownsContext", !1);
    H(this, "analyser", null);
    H(this, "ownsAnalyser", !1);
    H(this, "sourceNode", null);
    H(this, "timeDomainData", null);
    H(this, "rafId", null);
    // Cache MediaElementAudioSourceNode per element because Web Audio forbids creating it twice
    H(this, "elementSources", /* @__PURE__ */ new WeakMap());
    this.onLevel = t, this.options = {
      noiseFloor: e.noiseFloor ?? 0.015,
      gain: e.gain ?? 3.2,
      fftSize: e.fftSize ?? 512
    };
  }
  ensureAudioContext() {
    if (this.audioCtx && this.audioCtx.state !== "closed")
      return this.audioCtx;
    const t = window.AudioContext || window.webkitAudioContext;
    return this.audioCtx = new t(), this.ownsContext = !0, this.audioCtx;
  }
  /**
   * Attach an <audio> or <video> element playing TTS output.
   * Connects element -> AnalyserNode -> AudioContext.destination so audio plays normally.
   */
  attachAudioElement(t) {
    this.detach();
    const e = this.elementSources.get(t);
    let r, n;
    e && e.ctx.state !== "closed" ? (r = e.ctx, n = e.source, this.audioCtx = r, this.ownsContext = !1) : (r = this.ensureAudioContext(), n = r.createMediaElementSource(t), this.elementSources.set(t, { ctx: r, source: n })), r.state === "suspended" && r.resume().catch(() => {
    });
    const s = r.createAnalyser();
    s.fftSize = this.options.fftSize, s.smoothingTimeConstant = 0.5, n.connect(s), s.connect(r.destination), this.sourceNode = n, this.analyser = s, this.ownsAnalyser = !0, this.timeDomainData = new Float32Array(new ArrayBuffer(s.fftSize * 4)), this.startLoop();
  }
  /**
   * Attach a MediaStream (e.g. WebRTC audio or microphone) without routing back to speakers.
   */
  attachMediaStream(t) {
    this.detach();
    const e = this.ensureAudioContext();
    e.state === "suspended" && e.resume().catch(() => {
    });
    const r = e.createMediaStreamSource(t), n = e.createAnalyser();
    n.fftSize = this.options.fftSize, n.smoothingTimeConstant = 0.5, r.connect(n), this.sourceNode = r, this.analyser = n, this.ownsAnalyser = !0, this.timeDomainData = new Float32Array(new ArrayBuffer(n.fftSize * 4)), this.startLoop();
  }
  attachAudioNode(t, e) {
    if (this.detach(), !t)
      return;
    if (e !== void 0) {
      const s = t;
      this.audioCtx = s, this.ownsContext = !1;
      const a = s.createAnalyser();
      a.fftSize = this.options.fftSize, a.smoothingTimeConstant = 0.5, e.connect(a), this.sourceNode = e, this.analyser = a, this.ownsAnalyser = !0, this.timeDomainData = new Float32Array(new ArrayBuffer(a.fftSize * 4)), this.startLoop();
      return;
    }
    const r = t;
    this.analyser = r, this.ownsAnalyser = !1, this.sourceNode = null;
    const n = Math.max(32, r.fftSize || this.options.fftSize);
    this.timeDomainData = new Float32Array(new ArrayBuffer(n * 4)), this.startLoop();
  }
  startLoop() {
    this.rafId !== null && cancelAnimationFrame(this.rafId);
    const t = () => {
      if (!this.analyser) return;
      const e = Math.max(32, this.analyser.fftSize || this.options.fftSize);
      (!this.timeDomainData || this.timeDomainData.length !== e) && (this.timeDomainData = new Float32Array(new ArrayBuffer(e * 4))), this.analyser.getFloatTimeDomainData(this.timeDomainData);
      let r = 0;
      for (let a = 0; a < this.timeDomainData.length; a++) {
        const o = this.timeDomainData[a];
        r += o * o;
      }
      const n = Math.sqrt(r / this.timeDomainData.length), s = n <= this.options.noiseFloor ? 0 : Math.min(1, (n - this.options.noiseFloor) * this.options.gain);
      this.onLevel(s), this.rafId = requestAnimationFrame(t);
    };
    this.rafId = requestAnimationFrame(t);
  }
  detach() {
    if (this.rafId !== null && (cancelAnimationFrame(this.rafId), this.rafId = null), this.ownsAnalyser) {
      if (this.sourceNode && this.analyser)
        try {
          this.sourceNode.disconnect(this.analyser);
        } catch {
        }
      if (this.analyser)
        try {
          this.analyser.disconnect();
        } catch {
        }
    }
    this.analyser = null, this.ownsAnalyser = !1, this.sourceNode = null, this.timeDomainData = null, this.onLevel(0);
  }
  destroy() {
    this.detach(), this.ownsContext && this.audioCtx && this.audioCtx.state !== "closed" && this.audioCtx.close().catch(() => {
    }), this.audioCtx = null, this.ownsContext = !1;
  }
}
class qx {
  constructor(t) {
    H(this, "engine");
    H(this, "audioLipSync");
    H(this, "controlClient", null);
    H(this, "characterId");
    H(this, "globalAliases");
    H(this, "characterAliases");
    H(this, "dynamicProfiles", /* @__PURE__ */ new Map());
    H(this, "defaultIdleResetDelayMs");
    H(this, "defaultMotionCooldownMs");
    H(this, "idleResetDelayMs");
    H(this, "emotionDecayHalfLifeSec");
    H(this, "ttsDoneSafetyTimeoutMs");
    H(this, "toolThinkingEmotion");
    H(this, "textSpeechFallback");
    H(this, "motionCooldownMs");
    H(this, "lastAutoMotionAt", 0);
    H(this, "audioAttached", !1);
    H(this, "externalSpeechEnergyActive", !1);
    H(this, "ttsExpectedForTurn", !1);
    H(this, "doneReceivedDuringTts", !1);
    H(this, "idleTimer", null);
    H(this, "decayTimer", null);
    H(this, "ttsSafetyTimer", null);
    H(this, "onEmotionApplied");
    H(this, "destroyed", !1);
    var r;
    const e = typeof t.container == "string" ? document.querySelector(t.container) : t.container;
    if (!e)
      throw new Error(`NyxLive2D container not found: ${String(t.container)}`);
    if (this.characterId = ((r = t.characterId) == null ? void 0 : r.toLowerCase()) ?? null, this.globalAliases = { ...Io }, t.emotionAliases)
      for (const [n, s] of Object.entries(t.emotionAliases))
        this.globalAliases[n.toLowerCase()] = s;
    if (this.characterAliases = {}, t.characterAliases)
      for (const [n, s] of Object.entries(t.characterAliases)) {
        const a = {};
        for (const [o, h] of Object.entries(s))
          a[o.toLowerCase()] = h;
        this.characterAliases[n.toLowerCase()] = a;
      }
    if (this.defaultIdleResetDelayMs = t.idleResetDelayMs === void 0 ? 3e4 : t.idleResetDelayMs, this.defaultMotionCooldownMs = t.motionCooldownMs ?? 3500, this.idleResetDelayMs = this.defaultIdleResetDelayMs, this.motionCooldownMs = this.defaultMotionCooldownMs, this.emotionDecayHalfLifeSec = t.emotionDecayHalfLifeSec ?? 35, this.ttsDoneSafetyTimeoutMs = t.ttsDoneSafetyTimeoutMs === void 0 ? 6e4 : t.ttsDoneSafetyTimeoutMs, this.toolThinkingEmotion = t.toolThinkingEmotion === void 0 ? "thinking" : t.toolThinkingEmotion, this.textSpeechFallback = t.textSpeechFallback ?? !0, this.onEmotionApplied = t.onEmotionApplied, this.engine = new zx(
      e,
      {
        onModelLoaded: (n, s) => {
          var h, l;
          const a = this.engine.getAvailableExpressions(), o = this.engine.getAvailableMotions();
          (h = this.controlClient) == null || h.reportViewerReady(n, s), (l = t.onModelLoaded) == null || l.call(t, n, a, o, s);
        },
        onStateChange: (n) => {
          var s, a;
          (s = this.controlClient) == null || s.reportState(n), (a = t.onStateChange) == null || a.call(t, n);
        },
        onTap: t.onTap,
        onError: t.onError
      },
      {
        schemaApiBase: t.controlWsUrl ? t.controlApiBase ?? "/api/live2d" : null,
        allowDragAndZoom: t.allowDragAndZoom ?? !0,
        globalMouseFollow: t.globalMouseFollow ?? !0,
        detectBoundParams: !1
      }
    ), t.autoBlink === !1 && this.engine.setAutoBlink(!1), t.autoBreath === !1 && this.engine.setAutoBreath(!1), t.physicsEnabled === !1 && this.engine.setPhysics(!1), this.engine.setEmotionBaseline(
      vn(this.characterId, this.dynamicProfiles)
    ), this.audioLipSync = new Wx((n) => {
      this.externalSpeechEnergyActive || this.engine.setLipSync(n);
    }, t.lipSyncOptions), t.controlWsUrl) {
      const n = (t.controlApiBase ?? "/api/live2d").replace(/\/$/, "");
      this.controlClient = new Yx({
        wsUrl: t.controlWsUrl,
        engine: this.engine,
        resolveModel: async (s) => {
          try {
            const a = await fetch(`${n}/models`);
            return a.ok ? (await a.json()).find((h) => h.id === s) ?? null : null;
          } catch {
            return null;
          }
        }
      }), this.controlClient.connect();
    }
  }
  hasLiveAudioSource() {
    return this.audioAttached || this.externalSpeechEnergyActive;
  }
  applyActiveCharacterProfileSettings() {
    const t = this.characterId ? this.dynamicProfiles.get(this.characterId) : void 0;
    this.engine.setEmotionBaseline(
      vn(this.characterId, this.dynamicProfiles)
    ), this.idleResetDelayMs = t && t.idleResetDelayMs !== void 0 ? t.idleResetDelayMs : this.defaultIdleResetDelayMs, this.motionCooldownMs = t && t.motionCooldownMs !== void 0 ? t.motionCooldownMs : this.defaultMotionCooldownMs;
  }
  getEffectiveAliases() {
    const t = { ...this.globalAliases };
    if (this.characterId && this.characterAliases[this.characterId] && Object.assign(t, this.characterAliases[this.characterId]), this.characterId) {
      const e = this.dynamicProfiles.get(this.characterId);
      e != null && e.aliases && Object.assign(t, e.aliases);
    }
    return t;
  }
  cancelIdleTimer() {
    this.idleTimer !== null && (window.clearTimeout(this.idleTimer), this.idleTimer = null), this.decayTimer !== null && (window.clearTimeout(this.decayTimer), this.decayTimer = null);
  }
  cancelTtsSafetyTimer() {
    this.ttsSafetyTimer !== null && (window.clearTimeout(this.ttsSafetyTimer), this.ttsSafetyTimer = null);
  }
  armTtsSafetyTimer(t = 0) {
    if (this.cancelTtsSafetyTimer(), !this.ttsDoneSafetyTimeoutMs || this.ttsDoneSafetyTimeoutMs <= 0) return;
    const e = Math.max(this.ttsDoneSafetyTimeoutMs, t + 5e3);
    this.ttsSafetyTimer = window.setTimeout(() => {
      this.destroyed || !this.ttsExpectedForTurn || this.notifySpeechEnded();
    }, e);
  }
  scheduleIdleReset(t = 0) {
    if (this.cancelIdleTimer(), !this.idleResetDelayMs || this.idleResetDelayMs <= 0) return;
    const e = Math.max(0, t), r = e + Math.min(3e3, Math.round(this.idleResetDelayMs * 0.25));
    this.decayTimer = window.setTimeout(() => {
      this.destroyed || (this.engine.setThinking(!1), this.engine.beginEmotionDecay(this.emotionDecayHalfLifeSec));
    }, r);
    const n = e + this.idleResetDelayMs;
    this.idleTimer = window.setTimeout(() => {
      this.destroyed || (this.engine.setThinking(!1), this.setExpression(null), this.playMotion("Idle", 0, 1));
    }, n);
  }
  async triggerAutoMotion(t) {
    if (!t || !t.trim()) return !1;
    const e = performance.now();
    if (e - this.lastAutoMotionAt < this.motionCooldownMs)
      return !1;
    const r = await this.playMotionByName(t, 2);
    return r && (this.lastAutoMotionAt = e), r;
  }
  /**
   * Dynamically register and activate a Nyx SSOT character emotion profile
   * (`GET /api/characters/{character_id}/emotion-profile`).
   * Safely normalizes `snake_case` JSON without throwing; offline built-in recipes remain as fallback.
   */
  loadEmotionProfile(t) {
    const e = Pc(t);
    e && (this.dynamicProfiles.set(e.characterId, e), this.characterId = e.characterId, this.applyActiveCharacterProfileSettings());
  }
  async loadModelUrl(t, e, r = !1) {
    this.cancelIdleTimer(), this.cancelTtsSafetyTimer(), await this.engine.loadModelUrl(t, e, r), this.applyActiveCharacterProfileSettings();
  }
  async setCharacter(t, e) {
    this.characterId = t.trim().toLowerCase(), this.applyActiveCharacterProfileSettings(), e && await this.loadModelUrl(e, t);
  }
  /**
   * Resolve a Nyx `[EMO]` tag (e.g. "slight_smile", "sigh", "neutral") into a continuous
   * VAD + AU recipe + preset `.exp3.json` expression (and optional motion with cooldown).
   */
  async setEmotion(t, e) {
    var l;
    const r = this.engine.getAvailableExpressions(), n = vn(this.characterId, this.dynamicProfiles), s = kx(
      t,
      this.characterId,
      r,
      this.getEffectiveAliases(),
      this.dynamicProfiles
    ), a = Ux(s, e == null ? void 0 : e.intensity, n);
    await this.engine.applyEmotionRecipe(a);
    const o = typeof (e == null ? void 0 : e.motion) == "string" && e.motion.trim() ? e.motion.trim() : a.motion;
    o && await this.triggerAutoMotion(o);
    const h = {
      requested: t ?? null,
      resolved: a.resolvedExpression,
      matchedVia: a.matchedVia === "profile" || a.matchedVia === "character" || a.matchedVia === "global" ? "exact" : a.matchedVia,
      unmatched: a.matchedVia === "fallback" ? t ?? null : null
    };
    return (l = this.onEmotionApplied) == null || l.call(this, h, a), h;
  }
  /**
   * Apply a speech chunk at the exact playback start time (e.g. Web Audio scheduler / `audio.onplay`).
   * Respects Nyx's `emotion: null` rule (keeps current emotion when `emotion` is null/empty).
   * Supports optional `intensity` (0..1), `motion` override, and `durationMs`.
   */
  async applySpeechChunk(t) {
    return this.cancelIdleTimer(), this.engine.setThinking(!1), this.ttsExpectedForTurn && this.doneReceivedDuringTts && this.armTtsSafetyTimer(t.durationMs ?? 0), t.triggerTextFallback && t.text && this.engine.triggerTextSpeech(t.text, t.durationMs), typeof t.emotion == "string" && t.emotion.trim() !== "" ? this.setEmotion(t.emotion, {
      intensity: t.intensity,
      motion: t.motion
    }) : (typeof t.motion == "string" && t.motion.trim() !== "" && await this.triggerAutoMotion(t.motion), null);
  }
  /**
   * Called by the frontend TTS audio scheduler when the entire turn's audio queue has finished.
   * Starts the two-stage conversational afterglow decay -> idle reset sequence.
   */
  notifySpeechEnded() {
    this.ttsExpectedForTurn = !1, this.doneReceivedDuringTts = !1, this.cancelTtsSafetyTimer(), this.engine.setThinking(!1);
    const t = this.engine.getRemainingTextSpeechMs();
    this.scheduleIdleReset(t);
  }
  /**
   * Barge-in interruption (e.g. user sends a new message mid-speech or switches character).
   * Immediately halts mouth openness, speech micro-motions, thinking, and anticipation,
   * while allowing the active emotion to converge smoothly back toward baseline.
   */
  interruptSpeech() {
    this.ttsExpectedForTurn = !1, this.doneReceivedDuringTts = !1, this.cancelIdleTimer(), this.cancelTtsSafetyTimer(), this.engine.stopSpeechPerformance(), this.engine.beginEmotionDecay(Math.min(this.emotionDecayHalfLifeSec, 4)), this.idleResetDelayMs && this.idleResetDelayMs > 0 && (this.idleTimer = window.setTimeout(() => {
      this.destroyed || (this.setExpression(null), this.playMotion("Idle", 0, 1));
    }, this.idleResetDelayMs));
  }
  /**
   * Directly trigger a preset expression by exact name (or `null` to reset to neutral).
   */
  async setExpression(t) {
    await this.engine.setExpression(t);
  }
  async playMotion(t, e = 0, r = 2) {
    return this.engine.playMotion(t, e, r);
  }
  async playMotionByName(t, e = 2) {
    const r = t.trim().toLowerCase(), n = this.engine.getAvailableMotions().find((s) => s.name.toLowerCase() === r);
    return n ? this.engine.playMotion(n.group, n.index, e) : !1;
  }
  /**
   * Drop-in handler for JSON messages from Nyx's `/ws/chat/{character_id}` WebSocket.
   * Handles `tool_status`, `ttft`, `chunk` (`tts_expected`, `emotion: null`, `intensity`, `motion`),
   * `tts_fallback`, `done`, and `error`.
   */
  async handleNyxEvent(t) {
    if (!t || typeof t != "object") return null;
    switch (t.type) {
      case "ttft":
        return this.cancelIdleTimer(), this.cancelTtsSafetyTimer(), this.ttsExpectedForTurn = !1, this.doneReceivedDuringTts = !1, this.engine.triggerAnticipation(), null;
      case "tool_status": {
        this.cancelIdleTimer();
        const e = String(t.status ?? t.state ?? t.phase ?? "").toLowerCase(), r = t.active === !0 || e === "start" || e === "started" || e === "running" || e === "calling", n = t.active === !1 || e === "end" || e === "ended" || e === "done" || e === "complete" || e === "completed";
        return r ? (this.engine.setThinking(!0), this.toolThinkingEmotion ? this.setEmotion(this.toolThinkingEmotion) : null) : (n && (this.engine.setThinking(!1), this.scheduleIdleReset()), null);
      }
      case "chunk":
        return this.cancelIdleTimer(), this.engine.setThinking(!1), t.tts_expected === !0 ? (this.ttsExpectedForTurn = !0, this.cancelTtsSafetyTimer(), null) : (this.textSpeechFallback && !this.hasLiveAudioSource() && typeof t.text == "string" && t.text.trim() && this.engine.triggerTextSpeech(t.text), typeof t.emotion == "string" && t.emotion.trim() !== "" ? this.setEmotion(t.emotion, {
          intensity: t.intensity,
          motion: t.motion
        }) : (typeof t.motion == "string" && t.motion.trim() !== "" && await this.triggerAutoMotion(t.motion), null));
      case "tts_fallback": {
        this.cancelIdleTimer(), this.engine.setThinking(!1);
        let e = 0;
        typeof t.text == "string" && t.text.trim() && (e = this.engine.triggerTextSpeech(t.text));
        let r = null;
        return typeof t.emotion == "string" && t.emotion.trim() !== "" ? r = await this.setEmotion(t.emotion, {
          intensity: t.intensity,
          motion: t.motion
        }) : typeof t.motion == "string" && t.motion.trim() !== "" && await this.triggerAutoMotion(t.motion), this.doneReceivedDuringTts && this.armTtsSafetyTimer(e), r;
      }
      case "done": {
        if (this.engine.setThinking(!1), this.ttsExpectedForTurn)
          return this.doneReceivedDuringTts = !0, this.armTtsSafetyTimer(this.engine.getRemainingTextSpeechMs()), null;
        const e = this.engine.getRemainingTextSpeechMs();
        return this.scheduleIdleReset(e), null;
      }
      case "error":
        return this.ttsExpectedForTurn = !1, this.doneReceivedDuringTts = !1, this.cancelIdleTimer(), this.cancelTtsSafetyTimer(), this.engine.stopSpeechPerformance(), this.engine.beginEmotionDecay(1.2), await this.setExpression(null), null;
      default:
        return null;
    }
  }
  setLipSync(t) {
    this.engine.setLipSync(t);
  }
  /**
   * Optional direct external speech energy feed (0..1 per frame).
   * Pass `null` to release external control and return to attached audio / text fallback.
   */
  setExternalSpeechEnergy(t) {
    if (t === null) {
      this.externalSpeechEnergyActive = !1, this.engine.setLipSync(0);
      return;
    }
    this.externalSpeechEnergyActive = !0;
    const e = Number.isFinite(t) ? Math.max(0, Math.min(1, t)) : 0;
    this.engine.setLipSync(e);
  }
  attachAudioElement(t) {
    this.audioAttached = !0, this.audioLipSync.attachAudioElement(t);
  }
  attachMediaStream(t) {
    this.audioAttached = !0, this.audioLipSync.attachMediaStream(t);
  }
  attachAudioNode(t, e) {
    if (!t) {
      this.audioAttached = !1, this.audioLipSync.detach();
      return;
    }
    this.audioAttached = !0, e !== void 0 ? this.audioLipSync.attachAudioNode(t, e) : this.audioLipSync.attachAudioNode(t);
  }
  detachAudio() {
    this.audioAttached = !1, this.audioLipSync.detach();
  }
  setPhysics(t, e) {
    this.engine.setPhysics(t, e);
  }
  setAutoBlink(t) {
    this.engine.setAutoBlink(t);
  }
  setAutoBreath(t) {
    this.engine.setAutoBreath(t);
  }
  setMouseFollow(t) {
    this.engine.setMouseFollow(t);
  }
  resetView() {
    this.engine.resetView();
  }
  resize() {
    this.engine.resize();
  }
  getAvailableExpressions() {
    return this.engine.getAvailableExpressions();
  }
  getAvailableMotions() {
    return this.engine.getAvailableMotions();
  }
  getState() {
    return this.engine.getState();
  }
  destroy() {
    var t;
    this.destroyed = !0, this.cancelIdleTimer(), this.cancelTtsSafetyTimer(), this.audioLipSync.destroy(), (t = this.controlClient) == null || t.destroy(), this.engine.destroy();
  }
}
async function Jx(i) {
  const t = new qx(i);
  return i.modelUrl && await t.loadModelUrl(i.modelUrl, i.modelId), t;
}
export {
  Wx as AudioLipSync,
  wc as CHARACTER_BASELINES,
  Yx as ControlClient,
  tr as DEFAULT_BASELINE_VAD,
  Io as DEFAULT_EMOTION_ALIASES,
  Gx as EmotionStateEngine,
  hi as GLOBAL_EMOTION_RECIPES,
  Xx as IdleController,
  Vx as LipSyncController,
  zx as Live2DEngine,
  pn as NYX_CHARACTER_EMOTION_RECIPES,
  qx as NyxLive2DAdapter,
  Hx as ParamTweener,
  jx as SpeechPerformanceController,
  Kx as clearDynamicEmotionProfiles,
  Jx as createNyxLive2D,
  vn as getCharacterBaseline,
  Mc as getRegisteredEmotionProfile,
  Pc as normalizeEmotionProfile,
  Zx as registerEmotionProfile,
  Lx as resolveEmotion,
  kx as resolveEmotionRecipe,
  Ux as scaleEmotionRecipeIntensity
};
