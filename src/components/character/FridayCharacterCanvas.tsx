import * as React from "react";
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";

import {
  fridayCharacterController,
  type FridayCharacterController,
} from "@/character/controller";
import type { CharacterClipName } from "@/character/expressions";
import { cn } from "@/lib/utils";

export interface FridayCharacterCanvasProps {
  controller?: FridayCharacterController;
  glbUrl?: string;
  fallbackUrl?: string;
  className?: string;
  interactive?: boolean;
  paused?: boolean;
  onClickCharacter?: () => void;
}

function hasWebGLSupport(): boolean {
  if (typeof window === "undefined" || typeof document === "undefined") return false;
  try {
    const c = document.createElement("canvas");
    return Boolean(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}

export function FridayCharacterCanvas({
  controller = fridayCharacterController,
  glbUrl = "/character/friday_v2.glb",
  fallbackUrl = "/character/friday_fallback.png",
  className,
  interactive = true,
  paused = false,
  onClickCharacter,
}: FridayCharacterCanvasProps) {
  const hostRef = React.useRef<HTMLDivElement | null>(null);
  const [fallbackMode, setFallbackMode] = React.useState<boolean>(() => !hasWebGLSupport());
  const [loaded, setLoaded] = React.useState<boolean>(false);
  const pausedRef = React.useRef(paused);
  pausedRef.current = paused;

  React.useEffect(() => {
    if (fallbackMode || !hostRef.current) return;
    const container = hostRef.current;

    let renderer: THREE.WebGLRenderer | null = null;
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: "high-performance",
      });
    } catch {
      setFallbackMode(true);
      return;
    }

    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.08;
    renderer.setClearColor(0x000000, 0);

    const canvas = renderer.domElement;
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    canvas.style.display = "block";
    container.appendChild(canvas);

    const onContextLost = (ev: Event) => {
      ev.preventDefault();
      setFallbackMode(true);
    };
    canvas.addEventListener("webglcontextlost", onContextLost);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 40);
    camera.position.set(0, 0.08, 5.55);
    camera.lookAt(0, 0.02, 0);

    // Editorial 3-point studio lights + cobalt rim matching Blender pipeline
    const ambient = new THREE.HemisphereLight(0xf3f6ff, 0x1e2230, 0.95);
    const key = new THREE.DirectionalLight(0xfff7ed, 1.55);
    key.position.set(2.6, 2.8, 3.6);
    const fill = new THREE.DirectionalLight(0xdbeafe, 0.72);
    fill.position.set(-3.0, 1.2, 2.5);
    const rim = new THREE.DirectionalLight(0x60a5fa, 1.25);
    rim.position.set(0.4, 2.4, -3.2);
    scene.add(ambient, key, fill, rim);

    let rootGroup: THREE.Object3D | null = null;
    let headObj: THREE.Object3D | null = null;
    let antennaObj: THREE.Object3D | null = null;
    let eyeL: THREE.Object3D | null = null;
    let eyeR: THREE.Object3D | null = null;
    let mixer: THREE.AnimationMixer | null = null;
    const clipActions = new Map<string, THREE.AnimationAction>();
    let activeClipName: CharacterClipName | null = null;
    const morphMeshes = new Map<string, THREE.Mesh>();
    const baseHeadPos = new THREE.Vector3();
    const baseHeadRot = new THREE.Euler();
    const baseAntennaRot = new THREE.Euler();
    const baseEyeLPos = new THREE.Vector3();
    const baseEyeRPos = new THREE.Vector3();

    const syncSize = () => {
      if (!renderer) return;
      const w = Math.max(1, container.clientWidth);
      const h = Math.max(1, container.clientHeight);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h, false);
    };
    syncSize();

    const resizeObserver =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => syncSize()) : null;
    resizeObserver?.observe(container);

    let disposed = false;
    const loader = new GLTFLoader();
    loader.load(
      glbUrl,
      (gltf) => {
        if (disposed) return;
        rootGroup = gltf.scene;
        scene.add(rootGroup);

        rootGroup.traverse((obj) => {
          if (obj.name === "Friday_Head") {
            headObj = obj;
            baseHeadPos.copy(obj.position);
            baseHeadRot.copy(obj.rotation);
          } else if (obj.name === "Antenna_Fin") {
            antennaObj = obj;
            baseAntennaRot.copy(obj.rotation);
          } else if (obj.name === "Eye_L") {
            eyeL = obj;
            baseEyeLPos.copy(obj.position);
          } else if (obj.name === "Eye_R") {
            eyeR = obj;
            baseEyeRPos.copy(obj.position);
          }
          if ((obj as THREE.Mesh).isMesh) {
            const mesh = obj as THREE.Mesh;
            if (mesh.morphTargetDictionary && mesh.morphTargetInfluences) {
              morphMeshes.set(mesh.name, mesh);
            }
          }
        });

        if (gltf.animations && gltf.animations.length > 0) {
          mixer = new THREE.AnimationMixer(rootGroup);
          for (const clip of gltf.animations) {
            const action = mixer.clipAction(clip);
            clipActions.set(clip.name, action);
          }
        }
        setLoaded(true);
      },
      undefined,
      () => {
        if (!disposed) setFallbackMode(true);
      },
    );

    let rafId = 0;
    let lastTime = performance.now();

    const animate = (now: number) => {
      rafId = window.requestAnimationFrame(animate);
      if (disposed || pausedRef.current || document.visibilityState === "hidden" || !renderer) {
        lastTime = now;
        return;
      }
      const dt = Math.min(0.08, Math.max(0.001, (now - lastTime) / 1000));
      lastTime = now;

      const pose = controller.step(dt);

      if (mixer) {
        if (pose.clip !== activeClipName) {
          const nextAction = clipActions.get(pose.clip);
          const prevAction = activeClipName ? clipActions.get(activeClipName) : undefined;
          if (nextAction) {
            nextAction.reset().play();
            if (prevAction && prevAction !== nextAction) {
              prevAction.crossFadeTo(nextAction, 0.28, true);
            }
          }
          activeClipName = pose.clip;
        }
        mixer.update(dt);
      }

      // Apply composable morph targets
      for (const [meshName, mesh] of morphMeshes.entries()) {
        const dict = mesh.morphTargetDictionary;
        const inf = mesh.morphTargetInfluences;
        if (!dict || !inf) continue;
        for (const [shapeName, idx] of Object.entries(dict)) {
          if (meshName.startsWith("CheekBlush_")) {
            if (shapeName === "blush") inf[idx] = pose.blush;
            else if (shapeName === "hide") inf[idx] = Math.max(0, 0.88 * (1 - pose.blush));
          } else {
            inf[idx] = pose.morphs[`${meshName}:${shapeName}`] ?? 0;
          }
        }
      }

      // Slide capsule optical eyes subtly across visor for crisp robotic gaze & side-eye
      if (eyeL) {
        eyeL.position.set(
          baseEyeLPos.x + pose.eyeGaze[0] * 0.22,
          baseEyeLPos.y,
          baseEyeLPos.z + pose.eyeGaze[1] * 0.16,
        );
      }
      if (eyeR) {
        eyeR.position.set(
          baseEyeRPos.x + pose.eyeGaze[0] * 0.22,
          baseEyeRPos.y,
          baseEyeRPos.z + pose.eyeGaze[1] * 0.16,
        );
      }
      if (antennaObj) {
        const moodTilt =
          pose.state === "sleepy" || pose.state === "offline"
            ? 0.28
            : pose.state === "excited" || pose.state === "celebrating" || pose.state === "curious"
              ? -0.16
              : 0;
        antennaObj.rotation.set(
          baseAntennaRot.x + moodTilt,
          baseAntennaRot.y,
          baseAntennaRot.z + pose.breathY * 2.4,
        );
      }
      if (headObj && !mixer) {
        headObj.position.set(baseHeadPos.x, baseHeadPos.y + pose.breathY, baseHeadPos.z);
        headObj.rotation.set(
          baseHeadRot.x + pose.headOffset[0],
          baseHeadRot.y + pose.headOffset[1],
          baseHeadRot.z + pose.headOffset[2],
        );
      } else if (rootGroup) {
        rootGroup.position.y = pose.breathY;
        rootGroup.rotation.set(
          pose.headOffset[0] * 0.65,
          pose.headOffset[1] * 0.85,
          pose.headOffset[2] * 0.65,
        );
      }

      renderer.render(scene, camera);
    };

    rafId = window.requestAnimationFrame(animate);

    return () => {
      disposed = true;
      window.cancelAnimationFrame(rafId);
      resizeObserver?.disconnect();
      canvas.removeEventListener("webglcontextlost", onContextLost);
      mixer?.stopAllAction();
      scene.traverse((obj) => {
        const mesh = obj as THREE.Mesh;
        if (mesh.isMesh) {
          mesh.geometry?.dispose();
          if (Array.isArray(mesh.material)) {
            mesh.material.forEach((m) => m.dispose());
          } else {
            mesh.material?.dispose();
          }
        }
      });
      renderer?.dispose();
      if (canvas.parentElement === container) {
        container.removeChild(canvas);
      }
    };
  }, [controller, fallbackMode, glbUrl]);

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!interactive || !hostRef.current) return;
    const rect = hostRef.current.getBoundingClientRect();
    const nx = ((e.clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1;
    const ny = -(((e.clientY - rect.top) / Math.max(1, rect.height)) * 2 - 1);
    controller.setPointer(nx, ny);
  };

  const handlePointerLeave = () => {
    if (interactive) controller.setPointer(0, 0);
  };

  const handleClick = () => {
    if (!interactive) return;
    controller.handleUserClick();
    onClickCharacter?.();
  };

  return (
    <div
      ref={hostRef}
      role={interactive ? "button" : undefined}
      tabIndex={interactive ? 0 : undefined}
      aria-label="Friday animated companion"
      onPointerMove={handlePointerMove}
      onPointerLeave={handlePointerLeave}
      onClick={handleClick}
      onKeyDown={(e) => {
        if (interactive && (e.key === "Enter" || e.key === " ")) {
          e.preventDefault();
          handleClick();
        }
      }}
      className={cn(
        "relative select-none overflow-hidden",
        interactive && "cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]",
        className,
      )}
    >
      {(fallbackMode || !loaded) && (
        <img
          src={fallbackUrl}
          alt="Friday companion"
          draggable={false}
          className={cn(
            "pointer-events-none absolute inset-0 h-full w-full object-contain transition-opacity duration-300",
            !fallbackMode && loaded ? "opacity-0" : "opacity-100",
          )}
        />
      )}
    </div>
  );
}

export default FridayCharacterCanvas;
