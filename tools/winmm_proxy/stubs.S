/* W1 pathfinder stubs (see ../gen_sites.py). Each replays the replaced instructions with the bit index wrapped once
 * modulo 0x102000, then jumps back through xs_back[k] (filled by xiyu_patch.c with module base + back rva).
 * No stack use, so [esp+0x18] in the SET stub is the same slot the original read. */
	.intel_syntax noprefix
	.text
	.globl _xd_stub_drw, _xa_stub_ab0, _xa_stub_ab1, _xa_stub_ab2, _xw_stub_wld, _xd_skip, _xa_fail
	.globl _xd_stub_dr2, _xd_stub_dr3, _xd_tail, _xd_skip2, _xd_baditem, _xd_isbad
	.globl _xt_stub_t84, _xt_skip, _xc_stub_cmp
	.globl _xui_name, _xui_child, _xui_parent, _xui_parent_again
	.globl _xj_stub_jgr, _xj_rec, _xj_top
	.globl _xg_thunk, _xg_subf
	.globl _xk_stub
	.globl _xtdb_stub, _xtdb_call_orig
	.globl _xs_stub_set, _xs_stub_t1, _xs_stub_t2, _xs_stub_t3, _xs_stub_hlp, _xs_back, _xb_thunk, _xb_uv, _xl_thunk, _xl_rli, _xc_thunk, _xc_fetch

_xs_stub_set:                       /* replaces: add ebx,[esp+0x18] ; cmp ebx,0x102010   (back: the original jae) */
	add ebx, dword ptr [esp + 0x18]
	cmp ebx, 0x102000
	jb 1f
	sub ebx, 0x102000
1:	cmp ebx, 0x102010
	jmp dword ptr [_xs_back + 0]

_xs_stub_t1:                        /* replaces: shr esi,6 ; and edx,[eax+esi*8] */
	cmp esi, 0x102000
	jb 1f
	sub esi, 0x102000
1:	shr esi, 6
	and edx, dword ptr [eax + esi*8]
	jmp dword ptr [_xs_back + 4]

_xs_stub_t2:
	cmp esi, 0x102000
	jb 1f
	sub esi, 0x102000
1:	shr esi, 6
	and edx, dword ptr [eax + esi*8]
	jmp dword ptr [_xs_back + 8]

_xs_stub_t3:
	cmp esi, 0x102000
	jb 1f
	sub esi, 0x102000
1:	shr esi, 6
	and edx, dword ptr [eax + esi*8]
	jmp dword ptr [_xs_back + 12]

_xs_stub_hlp:                       /* replaces: shr esi,6 ; and edi,[eax+esi*8] */
	cmp esi, 0x102000
	jb 1f
	sub esi, 0x102000
1:	shr esi, 6
	and edi, dword ptr [eax + esi*8]
	jmp dword ptr [_xs_back + 16]

_xb_thunk:                          /* replaces: call 0xb7dc70 (cdecl uv(out, campaign, pos)) in the battlefield picker (rva 0xb93720) */
	push dword ptr [esp + 0xc]          /* pos */
	push dword ptr [esp + 0xc]          /* campaign */
	push dword ptr [esp + 0xc]          /* out */
	call dword ptr [_xb_uv]             /* the engine's own u/v */
	add esp, 0xc
	push dword ptr [esp + 0x220]        /* battle type: the picker's 5th argument ([esp+0x210] in its frame, +0xc pushes, +4 return) */
	push dword ptr [esp + 0x8]          /* out */
	call _xb_remap
	add esp, 8
	mov eax, dword ptr [esp + 4]        /* the original returns out in eax */
	ret

_xg_thunk:                          /* 1.0 XTS: replaces call 0x735970 (faction record -> subculture record; thiscall, no stack args, plain ret) at rva 0xb7df0e */
	call dword ptr [_xg_subf]           /* the original, ecx as the caller set it (the faction record) */
	push eax
	call _xg_choose                     /* cdecl: the record the engine will build the tile-upgrade group names from */
	add esp, 4
	ret

_xk_stub:                           /* 1.0 XKD: replaces sub esp,0xc ; cmp dword ptr [esp+0x10],0 at rva 0xaeff50 (the display-set lookup) */
	pushad                              /* entry esp = esp + 32 */
	lea eax, [esp + 32]
	push eax                            /* esp at entry (the caller's frame starts at +4 + 3 args) */
	push ebx                            /* the caller's ebx (the display at three of the four town sites) */
	push dword ptr [eax]                /* return address: which caller */
	lea edx, [eax + 4]
	push edx                            /* &args[0]: faction, subculture, culture (changed in place) */
	push ecx                            /* the display resources */
	call _xk_pick
	add esp, 20
	popad
	sub esp, 0xc                        /* the replaced instructions; the flags of the cmp are what the original "je" reads */
	cmp dword ptr [esp + 0x10], 0
	jmp dword ptr [_xs_back + 140]      /* site 35 -> 0xaeff58 */

_xl_thunk:                          /* replaces: call 0x94d7f0 (region_lookup_index, thiscall, no stack args) at 17 MapImage sites */
	call dword ptr [_xl_rli]            /* ecx = region, as the caller set it */
	cmp eax, 0xff
	jb 1f
	or eax, 0xffffffff                  /* >= 255 (and -1): "no region" -> slot 255 after & 0xff, which no pixel uses */
1:	ret

_xc_thunk:                          /* replaces: call 0xc83d10 (bucket fetch, thiscall, 1 word arg, ret 4) in the CAI handle lookup 0xc83c40 */
	movzx eax, word ptr [esp + 4]       /* bucket = handle & 0x1ff, pushed by the caller */
	cmp eax, 0x1ff                      /* "no handle" (as the Mac build checks) */
	je 1f
	cmp eax, dword ptr [ecx + 8]        /* the table's bucket count (412 in our world) */
	jae 1f
	jmp dword ptr [_xc_fetch]           /* in range: the original fetch, same stack (it returns with ret 4) */
1:	mov eax, offset _xc_empty           /* an empty bucket: count 0 -> the caller's "not found" path */
	ret 4

/* 0.8.1-a (11-15). Site indices after the 17 lookup sites: DRW 24, AB0 25, AB1 26, AB2 27, WLD 28 (xs_back + 4*index). */
_xd_stub_drw:                       /* replaces: mov edi,[ecx+0x34] ; mov ecx,edi   in the draw function 0x18db540 (esi, edi pushed) */
	mov edi, dword ptr [ecx + 0x34]
	push eax                             /* 1.0-cg-tdb3 (12-05): EAX is LIVE here - it holds the result of call [eax+0x3c] at 0x18db57f, and
	                                      * 0x18db594 stores it in [edi+0x40]. tdb2 and earlier returned with EAX = the probe verdict (0), so every
	                                      * campaign terrain draw item got [edi+0x40] = 0: on Windows the land vanished under the sea plane
	                                      * (ROG bisect 12-05, XIYU_OFF=DRW alone restores it). Keep the caller's EAX across the probe, as T84 does. */
	pushad
	pushfd
	push edi
	call _xd_isbad                       /* 0.9-hf2b: the old test-only-null guard let 0x00000007 through and crashed at 18db591 (player 11-22) */
	add esp, 4
	mov dword ptr [esp + 0x20], eax      /* PUSHAD's EAX slot so POPAD yields the verdict */
	popfd
	popad
	test eax, eax
	pop eax                              /* the caller's EAX back (pop leaves the flags of the test alone) */
	jnz 1f
	mov edi, dword ptr [ecx + 0x34]      /* replay after popad restored ecx */
	mov ecx, edi
	jmp dword ptr [_xs_back + 96]        /* -> 0x18db591, as before */
1:	pushad
	pushfd
	push 5                                /* k=5 for the DRW site in xd_baditem */
	call _xd_baditem
	add esp, 4
	popfd
	popad
	jmp dword ptr [_xd_skip]             /* -> 0x18db757 (the function's own exit) */

/* 0.9-hotfix (11-21). The per-item render resource inside the draw loops (see ../gen_sites.py DR2/DR3).
 * A pointer that is null, not 4-byte aligned, or outside the user-mode range cannot be an object, so the item is dropped and the loop
 * continues. The choice of "bad pointer" is deliberately conservative: it never rejects a value the engine could legitimately hold,
 * because every real C++ object in a 32-bit process is 4-byte aligned and below 0x80000000 (the game is not LAA: address space
 * measured at 2.7-3.5 GB of the 4 GB limit, all user range). */

_xd_stub_dr2:                       /* replaces, at 0x18db6ba: mov edi,[eax+0x34] ; mov eax,[esp+0x14] ; inc eax   (back: 0x18db6c2) */
	mov edi, dword ptr [eax + 0x34]
	pushad
	pushfd
	push edi
	call _xd_isbad                       /* 1 = this pointer cannot be an object (see xd_isbad in xiyu_patch.c) */
	add esp, 4
	mov dword ptr [esp + 0x20], eax     /* PUSHAD saves EAX first, i.e. at the highest of its 8 dwords; PUSHFD adds 4 more, so EAX is [esp+0x20]. POPAD reads EAX from exactly there. */
	popfd                                /* the caller's flags back; esp shifts by 4 */
	popad                                /* every register restored, eax = the probe result */
	                                  /* note: popfd restored the flags, and popad does not touch them, so the caller's flags survive */
	test eax, eax
	jnz 1f
	mov eax, dword ptr [esp + 0x14]      /* replay the replaced instructions */
	inc eax
	jmp dword ptr [_xs_back + 116]       /* -> 0x18db6c2, as before */
1:	pushad
	pushfd
	push 2
	call _xd_baditem                     /* log (rate-limited) */
	add esp, 4
	popfd
	popad
	mov esi, 1                           /* exactly what 0x18db6b2 does when an item is entered: one item consumed */
	jmp dword ptr [_xd_tail]             /* -> 0x18db736: reload edi=[esp+0x14], edx=[esp+0x1c]; add edi,esi / cmp / jb 0x18db618 */

_xd_stub_dr3:                       /* replaces, at 0x18da52f: mov eax,[ecx+0x34] ; mov ecx,eax ; mov [esp+0x1c],eax   (back: 0x18da538) */
	mov eax, dword ptr [ecx + 0x34]
	pushad
	pushfd
	push eax
	call _xd_isbad                       /* 1 = this pointer cannot be an object (see xd_isbad in xiyu_patch.c) */
	add esp, 4
	mov dword ptr [esp + 0x20], eax     /* PUSHAD saves EAX first, i.e. at the highest of its 8 dwords; PUSHFD adds 4 more, so EAX is [esp+0x20]. POPAD reads EAX from exactly there. */
	popfd                                /* the caller's flags back; esp shifts by 4 */
	popad                                /* every register restored, eax = the probe result */
	                                  /* note: popfd restored the flags, and popad does not touch them, so the caller's flags survive */
	test eax, eax
	jnz 1f
	mov eax, dword ptr [ecx + 0x34]      /* replay, after popad put the original ecx back */
	mov ecx, eax                         /* replay */
	mov dword ptr [esp + 0x1c], eax      /* replay */
	jmp dword ptr [_xs_back + 120]       /* -> 0x18da538, as before */
1:	pushad
	pushfd
	push 3
	call _xd_baditem
	add esp, 4
	popfd
	popad
	jmp dword ptr [_xd_skip2]            /* -> 0x18da72f: pop esi, pop edi, pop ebp, pop ebx, add esp 0x50, ret 0xc
	                                      *    (the function's own "no more items" exit; same frame, esi was pushed at 0x18da51c) */

/* join_garrison at 0x84c050 reads the navy force through getter 0x716ee0 after the
 * attach attempt. Repair a null result before the existing T84 pointer check. */
_xt_stub_t84:                       /* replaces: mov esi, [eax+0x368] (back 0x84c2b9) */
	test eax, eax
	jnz .Lt84_validate
	pushad
	pushfd
	push ebp                             /* character */
	push ebx                             /* destination garrison */
	call _xjr_repair
	add esp, 8
	mov dword ptr [esp + 0x20], eax      /* restore the repaired force in eax */
	popfd
	popad
	test eax, eax
	jz .Lt84_empty
.Lt84_validate:
	push eax                             /* keep the candidate across the probe: A is not preserved otherwise */
	pushad
	pushfd
	push eax
	call _xd_isbad                       /* 1 = this pointer cannot be an object */
	add esp, 4
	mov dword ptr [esp + 0x20], eax      /* PUSHAD's EAX slot ([esp]=flags, +4 EDI, ..., +0x20 EAX) so POPAD yields the verdict */
	popfd
	popad                                /* all registers back; eax = the verdict */
	test eax, eax
	pop eax                              /* eax = the candidate again (pops the copy pushed first) */
	jnz 1f
	mov esi, dword ptr [eax + 0x368]     /* replay the replaced instruction */
	jmp dword ptr [_xs_back + 124]       /* -> 0x84c2b9, as before */
1:	pushad
	pushfd
	push 4
	call _xd_baditem
	add esp, 4
	popfd
	popad
.Lt84_empty:
	jmp dword ptr [_xt_skip]             /* -> 0x84c16e: this function's own "the list is empty" exit (used at 0x84c2e6) */

/* 0.9-hf2c (11-22). CMP: the comparator 0x794a50 (mov eax,[esp+4] ; mov ecx,[ecx+0x1c] ; cmp ecx,[eax+0x1c] ; sete al ; ret 4)
 * is handed a null argument (player log 11-22: 6 crashes at 0x794a57 reading [0+0x1c], called from 0x90cb15). Its caller 0x90cb00
 * already answers false itself when its own pointer is null, so "argument null -> not equal (al = 0)" is the code's own convention.
 * Below 0x10000 nothing can be an object, so no kernel call is needed here. Replaced: cmp + sete, 6 bytes; back 0x794a5d (ret 4). */
_xc_stub_cmp:
	cmp eax, 0x10000
	jb 1f
	cmp ecx, dword ptr [eax + 0x1c]      /* replay the replaced instructions */
	sete al
	jmp dword ptr [_xs_back + 128]       /* -> 0x794a5d, as before */
1:	pushad
	pushfd
	push 6
	call _xd_baditem
	add esp, 4
	popfd
	popad
	xor eax, eax                         /* al = 0: not equal */
	jmp dword ptr [_xs_back + 128]

/* 1.0 (11-23, JGR). The AI's join-garrison move planner 0xa179c0 (cdecl, 7 args, returns al) calls itself through the planner
 * 0xa19450 at 0xa1963f (return address 0xa19644, in _xj_rec) and, on our map, can do so without end: 7 stack overflows in the player
 * log of 11-22 (see ../gen_sites.py JGR). Entered from anywhere else, the stub records esp as the start of a chain. Entered from the
 * recursive site, it measures the stack the chain has used; past XJ_LIMIT bytes it answers "cannot" (eax = 0) before the function
 * has done anything, the function's own early exit (0xa17b65 xor al,al ; ret). cdecl: the caller removes the arguments.
 * Replaced: sub esp,0x14 ; push ebx ; mov ebx,[esp+0x28] (8 bytes); back 0xa179c8. */
	.set XJ_LIMIT, 0x10000
_xj_stub_jgr:
	push eax
	mov eax, dword ptr [esp + 4]         /* our return address */
	cmp eax, dword ptr [_xj_rec]
	jne 2f
	mov eax, dword ptr [_xj_top]
	sub eax, esp                         /* bytes of stack used since the chain began */
	cmp eax, XJ_LIMIT
	ja 3f
	pop eax
	jmp 1f
2:	lea eax, [esp + 4]                   /* esp at entry: a new chain starts here */
	mov dword ptr [_xj_top], eax
	pop eax
1:	sub esp, 0x14                        /* replay the replaced instructions */
	push ebx
	mov ebx, dword ptr [esp + 0x28]
	jmp dword ptr [_xs_back + 132]       /* -> 0xa179c8, as before */
3:	pop eax
	pushad
	pushfd
	push 7
	call _xd_baditem                     /* log (rate-limited) */
	add esp, 4
	popfd
	popad
	xor eax, eax                         /* al = 0: the plan cannot be built */
	ret

.macro ABSTUB k, off
_xa_stub_ab\k:                      /* replaces: jne 0x76b58a (campaign model load abort exit k); flags are the caller's cmp */
	jne 1f
	jmp dword ptr [_xs_back + \off]
1:	pushad
	pushfd
	push \k
	call _xa_abort
	add esp, 4
	popfd
	popad
	jmp dword ptr [_xa_fail]            /* -> 0x76b58a, the original target */
.endm
	ABSTUB 0, 100
	ABSTUB 1, 104
	ABSTUB 2, 108

_xw_stub_wld:                       /* replaces: mov [ebp+0x1c38],eax (the load stores WORLD) */
	mov dword ptr [ebp + 0x1c38], eax
	pushad
	pushfd
	push eax
	call _xw_world
	add esp, 4
	popfd
	popad
	jmp dword ptr [_xs_back + 112]      /* -> 0x76a3de */

/* UI Lua conditions. The shared name condition uses a string stored in the
 * event. Only the component event classes require their component to exist. */
_xui_name:
	test ecx, ecx
	jz .Lui_name_empty
	mov eax, dword ptr [ecx]
	cmp eax, dword ptr [_xui_vtables]
	je .Lui_name_component
	cmp eax, dword ptr [_xui_vtables + 4]
	je .Lui_name_component
	cmp eax, dword ptr [_xui_vtables + 8]
	je .Lui_name_component
	cmp eax, dword ptr [_xui_vtables + 12]
	jne .Lui_name_continue
.Lui_name_component:
	cmp dword ptr [ecx + 0x1c], 0
	je .Lui_name_empty
.Lui_name_continue:
	push edx
	call dword ptr [eax + 0x1c]
	jmp dword ptr [_xs_back + 144]
.Lui_name_empty:
	/* The skipped virtual getter would construct the other string at esp+4. */
	lea ecx, [esp + 0x10]
	call dword ptr [_xui_dtor]
	push 1
	call _xui_log_null
	add esp, 4
	xor eax, eax
	pop esi
	add esp, 0x18
	ret

_xui_child:
	test ecx, ecx
	jz .Lui_parent_empty
	mov eax, dword ptr [ecx]
	call dword ptr [eax + 0x20]
	test eax, eax
	jz .Lui_parent_empty
	jmp dword ptr [_xs_back + 148]

_xui_parent:
	test ecx, ecx
	jz .Lui_parent_empty
	mov eax, dword ptr [esi]
	call dword ptr [eax + 0x20]
	test eax, eax
	jz .Lui_parent_empty
	jmp dword ptr [_xs_back + 152]

_xui_parent_again:
	call dword ptr [eax + 0x20]
	test eax, eax
	jz .Lui_parent_empty
	lea ecx, [esp + 0x10]
	push ecx
	jmp dword ptr [_xs_back + 156]
.Lui_parent_empty:
	lea ecx, [esp + 0x10]
	call dword ptr [_xui_dtor]
	push 0
	call _xui_log_null
	add esp, 4
	xor eax, eax
	pop edi
	pop esi
	add esp, 0x14
	ret

_xtdb_stub:                          /* 1.0-cg-tdb2: replaces sub esp,0x38 ; push ebx ; push ebp ; push esi at rva 0x1929760 (thiscall, 1 stack arg, ret 4) */
	push ecx
	push edx
	push 0                               /* hit = 0 */
	mov eax, esp                         /* &hit */
	push eax
	push dword ptr [esp + 20]            /* arg1: query CA::String* (entry esp+4 + 4 pushes = +20) */
	push ecx                             /* this: tile_database* */
	call _xtdb_lookup
	add esp, 12
	pop edx                              /* hit */
	test edx, edx
	pop edx
	pop ecx
	jz 1f
	ret 4
1:	sub esp, 0x38                        /* fallback: replay replaced prologue and jump to 0x1929766 */
	push ebx
	push ebp
	push esi
	jmp dword ptr [_xs_back + 160]       /* site 40 -> 0x1929766 */

/* cdecl helper: unsigned xtdb_call_orig(unsigned db, unsigned query)
 * Calls vanilla 0x1929760 body via _xs_back[40] (0x1929766) with exact __thiscall frame. */
_xtdb_call_orig:
	push ebx
	push ebp
	push esi
	push edi
	mov ecx, dword ptr [esp + 20]        /* db (this) */
	push dword ptr [esp + 24]            /* query */
	call .Lxtdb_orig_tramp
	pop edi
	pop esi
	pop ebp
	pop ebx
	ret
.Lxtdb_orig_tramp:
	sub esp, 0x38
	push ebx
	push ebp
	push esi
	jmp dword ptr [_xs_back + 160]       /* -> 0x1929766 (vanilla body, returns with ret 4) */

/* 1.0-cg-tdb4 (12-05): the 秦 AI-turn loop (sites QN1-QN4 = indices 41-44). The pool loop 0xd18aa5 sets bl = 1 ("progress") whenever
 * something is left, even when the step min(left, cap) is 0 (cap 0 in one of our records), and loops while bl is set -> endless.
 * Each stub replays its block exactly and only drops "mov bl,1 ; add ; sub" for a zero step. Flags at the back address are dead
 * (add edx/ecx follows), eax is as the original leaves it. */
	.text
	.globl _xq_stub_qn1, _xq_stub_qn2, _xq_stub_qn3, _xq_stub_qn4
_xq_stub_qn1:
	mov ecx, dword ptr [esi + 0x60]
	test ecx, ecx
	jz 1f
	mov eax, dword ptr [ebp + 0xa0]
	cmp ecx, eax
	cmovae ecx, eax
	mov eax, dword ptr [esp + 0x2c]
	test ecx, ecx
	jz 1f                                /* step 0 (cap 0): no progress, nothing moved */
	mov bl, 1
	add dword ptr [edx + 0x28], ecx
	sub dword ptr [esi + 0x60], ecx
1:	jmp dword ptr [_xs_back + 164]
_xq_stub_qn2:
	mov edx, dword ptr [esi + 0x60]
	test edx, edx
	jz 1f
	mov eax, dword ptr [ebp + 0xa0]
	cmp edx, eax
	cmovae edx, eax
	mov eax, dword ptr [esp + 0x2c]
	test edx, edx
	jz 1f                                /* step 0 (cap 0): no progress, nothing moved */
	mov bl, 1
	add dword ptr [ecx + 0x14], edx
	sub dword ptr [esi + 0x60], edx
1:	jmp dword ptr [_xs_back + 168]
_xq_stub_qn3:
	mov ecx, dword ptr [esi + 0x64]
	test ecx, ecx
	jz 1f
	mov eax, dword ptr [ebp + 0xb0]
	cmp ecx, eax
	cmovae ecx, eax
	test ecx, ecx
	jz 1f                                /* step 0 (cap 0): no progress, nothing moved */
	mov bl, 1
	add dword ptr [edx], ecx
	sub dword ptr [esi + 0x64], ecx
1:	jmp dword ptr [_xs_back + 172]
_xq_stub_qn4:
	mov edx, dword ptr [esi + 0x64]
	test edx, edx
	jz 1f
	mov eax, dword ptr [ebp + 0xb0]
	cmp edx, eax
	cmovae edx, eax
	mov eax, dword ptr [esp + 0x2c]
	test edx, edx
	jz 1f                                /* step 0 (cap 0): no progress, nothing moved */
	mov bl, 1
	add dword ptr [ecx + 0x14], edx
	sub dword ptr [esi + 0x64], edx
1:	jmp dword ptr [_xs_back + 176]

/* 1.0-cg-tdb5 (12-06, #31 會稽): reinforcement entries with no entry point (sites RN1, RN2 = indices 45, 46). A port navy pulled into a
 * battle on a map without a naval entry point leaves [entry+0x50] null and Start crashed at E+0x3026c0. Non-null: exactly the original
 * instructions. Null: log (rate-limited in C, all registers and flags kept) and take the code's own path for "skip this entry". */
	.globl _xr_stub_rn1, _xr_stub_rn2, _xr_null1, _xr_null2, _xr_next1, _xr_exit2, _xr_call2
_xr_stub_rn1:                         /* replaces: mov ecx,[esi+eax+0x50] ; add esi,eax (next: call 0x3026c0) */
	mov ecx, dword ptr [esi + eax + 0x50]
	add esi, eax
	test ecx, ecx
	jz _xr_null1
	jmp dword ptr [_xs_back + 180]       /* -> 0x322c8f call 0x3026c0 */
_xr_null1:
	pushad
	pushfd
	push 1
	call _xr_log_null
	add esp, 4
	popfd
	popad
	jmp dword ptr [_xr_next1]            /* -> 0x322cac, the loop's next-entry path (as the jne at 0x322c96) */
_xr_stub_rn2:                         /* replaces: mov ecx,[ebx+0x50] ; call 0x301ea0 */
	mov ecx, dword ptr [ebx + 0x50]
	test ecx, ecx
	jz _xr_null2
	call dword ptr [_xr_call2]           /* base + 0x301ea0 (the original call was rel32) */
	jmp dword ptr [_xs_back + 184]       /* -> 0x2f1484 test al,al */
_xr_null2:
	pushad
	pushfd
	push 2
	call _xr_log_null
	add esp, 4
	popfd
	popad
	xor eax, eax                         /* al = 0 and ZF = 1, as "test al,al ; je 0x2f19bb" leaves them when 0x301ea0 says no */
	jmp dword ptr [_xr_exit2]            /* -> 0x2f19bb, the function's own exit (as the je at 0x2f1476) */


/* 1.0-cg-tdb6 (12-10, Feishu #99): the per-category entry accessor 0xb79d00 (thiscall: index, category byte; bounds-checked against
 * [this+cat*16+0x13c]) returns [array+index*4]. A player crashed after 3 h 47 min and two reloads (address space 3685/4095 MB, largest free
 * block 179 MB): the entry was 0x10, not a pointer, and 0xb799f0 read [0x10+0x28+4] at E+b79a17. All three callers (0xb79a00, 0xb79b07,
 * 0x1466e45) treat 0 as "no entry" and take their own default. Site BCE (index 47) replaces the accessor's tail
 *   mov eax,[eax+esi*4] ; pop esi ; pop ebx ; ret 8
 * and replays it. Usable entry (or 0): every register and flag exactly as the original. Unusable entry (below 64 KB, top of the address
 * space, or an unmapped / unreadable page): eax = 0, the value the accessor already returns for "no entry", nothing else changed.
 * Live-out at the return: eax (the entry), flags are dead (all callers test eax / ebx first), ecx/edx/ebx/esi/edi/ebp kept anyway. */
	.globl _xm_stub_bce
_xm_stub_bce:
	mov eax, dword ptr [eax + esi*4]
	pushad
	pushfd
	push eax
	call _xm_entry_bad                   /* cdecl; 0 = keep, 1 = unusable (logged, rate-limited, in C) */
	add esp, 4
	test eax, eax
	jz 1f
	mov dword ptr [esp + 0x20], 0        /* PUSHAD's EAX slot ([esp] = flags): popad yields eax = 0 */
1:	popfd
	popad
	pop esi
	pop ebx
	ret 8

/* 1.0-cg-tdb7 (12-10): reload guards (see xv.c and ../gen_sites.py TDB7). Site indices: TXS 48, MH1-MH4 49-52, DRB 53, CUL 54.
 * Every stub saves all registers and flags around the C predicate (pushad/pushfd) and changes only the one value the site hands on;
 * EAX is restored on every path where the original keeps it (playbook: the tdb2 DRW stub clobbered EAX -> "water world"). */
	.globl _xv_stub_txs, _xv_stub_mh1, _xv_stub_mh2, _xv_stub_mh3, _xv_stub_mh4, _xv_stub_drb, _xv_stub_cul
	.globl _xv_try_read, _xv_try_read_at, _xv_try_read_fail
/* tdb7b: int xv_try_read(unsigned a, unsigned *out) (cdecl). The one load that may fault is at _xv_try_read_at; the diag VEH
 * (xv_veh_fixup in diag.c) sees an access violation or guard-page hit with EIP exactly there, sets EIP = _xv_try_read_fail and
 * continues, so the caller gets 0 instead of a crash. Uses eax, ecx, edx only (caller-saved). */
_xv_try_read:
	mov ecx, dword ptr [esp + 4]
_xv_try_read_at:
	mov eax, dword ptr [ecx]
	mov edx, dword ptr [esp + 8]
	mov dword ptr [edx], eax
	mov eax, 1
	ret
_xv_try_read_fail:
	xor eax, eax
	ret
_xv_stub_txs:                       /* replaces, in the texture-slot setter 0x18d2b60: mov edi,[esp+0xc] ; mov [esi+0x18],edi   (back 0x18d2b6b) */
	mov edi, dword ptr [esp + 0xc]
	test edi, edi
	jz 1f                                /* null: the setter's own "no texture" (je 0x18d2bf3 right after); no call */
	pushad
	pushfd
	push edi
	call _xv_tex_bad                     /* cdecl; 1 = not a usable texture object (logged, rate-limited) */
	add esp, 4
	test eax, eax
	jz 2f
	mov dword ptr [esp + 4], 0           /* PUSHAD's EDI slot ([esp] = flags, then edi esi ebp esp ebx edx ecx eax): popad yields edi = 0 */
2:	popfd
	popad
1:	mov dword ptr [esi + 0x18], edi      /* replay with the (possibly cleared) value; the test edi,edi at the back address sets the flags */
	jmp dword ptr [_xs_back + 192]       /* -> 0x18d2b6b */

/* MH1-MH4 replace the first 9 bytes of each accessor (mov eax,[esp+4] ; and eax,0x0fffffff); the stub does the whole lookup in C and
 * returns with the accessor's own ret 4 (thiscall: ecx = the renderer, [esp+4] = handle). Only eax changes (the original also left
 * edx = slot and flags from its sub; both binders overwrite edx and test before any flag read: gen_sites.py MHB1/MHB2). */
_xv_stub_mh1:
	push 0x10
	jmp 9f
_xv_stub_mh2:
	push 0x14
	jmp 9f
_xv_stub_mh3:
	push 0x18
	jmp 9f
_xv_stub_mh4:
	push 0x1c
9:	pushad                               /* [esp]: 32 bytes of registers, then field, ret, handle */
	pushfd
	push dword ptr [esp + 0x24]          /* field */
	push dword ptr [esp + 0x30]          /* handle ([esp+0x2c] before this push) */
	push ecx                             /* this */
	call _xv_handle
	add esp, 12
	mov dword ptr [esp + 0x20], eax      /* PUSHAD's EAX slot */
	popfd
	popad
	lea esp, [esp + 4]                   /* drop the field (lea keeps the caller's flags) */
	ret 4

_xv_stub_drb:                       /* replaces, at the batch draw 0x1778390: sub esp,0x1c ; cmp dword [esp+0x30],0   (back 0x1778398, push ebx; the je at 0x17783a2 reads these flags) */
	cmp dword ptr [esp + 0x14], 0        /* arg5 == 0: the function's own early exit follows anyway; no check */
	je 1f
	pushad
	pushfd
	push dword ptr [esp + 0x48]          /* the 9th argument (cache): entry [esp+0x24] + 0x24 */
	push ecx                             /* the resource (this) */
	call _xv_res_bad
	add esp, 8
	test eax, eax
	jnz 2f
	popfd
	popad
1:	sub esp, 0x1c                        /* replay; flags from the cmp reach the je at 0x17783a2 (push/mov in between keep them) */
	cmp dword ptr [esp + 0x30], 0
	jmp dword ptr [_xs_back + 212]       /* -> 0x1778398 */
2:	popfd
	popad                                /* every register as at entry */
	ret 0x28                             /* = the early exit 0x1778527 with the frame unwound: callee-saved registers untouched, esp + 4 + 0x28 */

_xv_stub_cul:                       /* replaces, in the cull loop of 0x18d3370: mov eax,[ebx+edx+4] ; mov esi,[ebx+edx+8]   (back 0x18d3458: shl eax,6 ; add eax,esi ; cmp ; je empty) */
	mov eax, dword ptr [ebx + edx + 4]
	mov esi, dword ptr [ebx + edx + 8]
	test eax, eax
	jz 1f
	pushad
	pushfd
	push eax                             /* count */
	push esi                             /* data */
	call _xv_span_bad
	add esp, 8
	test eax, eax
	jz 2f
	mov dword ptr [esp + 0x20], 0        /* count 0 -> eax = esi after shl/add -> the loop's own je 0x18d34e5 (empty bucket) */
2:	popfd
	popad
1:	jmp dword ptr [_xs_back + 216]       /* -> 0x18d3458 */

	.data
	.balign 4
_xd_skip:
	.long 0
_xd_tail:
	.long 0
_xd_skip2:
	.long 0
_xt_skip:
	.long 0
_xa_fail:
	.long 0
_xc_empty:
	.long 0, 0, 0, 0
_xc_fetch:
	.long 0
_xl_rli:
	.long 0
_xb_uv:
	.long 0
_xj_rec:
	.long 0
_xj_top:
	.long 0
_xg_subf:
	.long 0
_xr_next1:
	.long 0
_xr_exit2:
	.long 0
_xr_call2:
	.long 0
_xs_back:
	.fill 55, 4, 0
