// three.js ships no type declarations of its own (they live in @types/three, which is not a dependency here): its
// imports are typed `any`. Used only by functions/splc-3d.ts, loaded on demand.
declare module "three";
