//! Cross-contract Bolero fuzzer for `vendor/wasm/receipt_anchor.wasm` (issue #203).
//!
//! Generates 1..=32 random leaves, builds a sorted-pair SHA-256 Merkle tree (promoting an odd
//! node at any level), anchors the root on the vendored `ReceiptAnchor` contract, and verifies
//! random leaf indices as well as tampered proofs, tampered leaves, and invalid batch inputs.

use super::std::{vec, vec::Vec};

use soroban_sdk::{testutils::Address as _, Address, Bytes, BytesN, Env, Vec as SVec};

mod receipt_anchor {
    soroban_sdk::contractimport!(file = "../../vendor/wasm/receipt_anchor.wasm");
}

const ITERATIONS: usize = 40;

fn hash_pair(env: &Env, a: &[u8; 32], b: &[u8; 32]) -> [u8; 32] {
    let (lo, hi) = if a <= b { (a, b) } else { (b, a) };
    let mut data = Bytes::from_array(env, lo);
    data.extend_from_array(hi);
    env.crypto().sha256(&data).to_array()
}

/// Sorted-pair SHA-256 Merkle tree over `leaves`, promoting an odd node to the next level.
fn build_merkle_tree(env: &Env, leaves: &[[u8; 32]]) -> ([u8; 32], Vec<Vec<[u8; 32]>>) {
    let mut proofs: Vec<Vec<[u8; 32]>> = leaves.iter().map(|_| Vec::new()).collect();
    let mut nodes: Vec<[u8; 32]> = leaves.to_vec();
    let mut covers: Vec<Vec<usize>> = (0..nodes.len()).map(|i| vec![i]).collect();

    while nodes.len() > 1 {
        let mut next_nodes: Vec<[u8; 32]> = Vec::new();
        let mut next_covers: Vec<Vec<usize>> = Vec::new();
        let mut i = 0;
        while i < nodes.len() {
            if i + 1 < nodes.len() {
                let (a, b) = (nodes[i], nodes[i + 1]);
                for leaf in &covers[i] {
                    proofs[*leaf].push(b);
                }
                for leaf in &covers[i + 1] {
                    proofs[*leaf].push(a);
                }
                let mut merged = covers[i].clone();
                merged.extend(covers[i + 1].iter());
                next_covers.push(merged);
                next_nodes.push(hash_pair(env, &a, &b));
                i += 2;
            } else {
                next_covers.push(covers[i].clone());
                next_nodes.push(nodes[i]);
                i += 1;
            }
        }
        nodes = next_nodes;
        covers = next_covers;
    }

    (nodes[0], proofs)
}

fn to_soroban_proof(env: &Env, proof: &[[u8; 32]]) -> SVec<BytesN<32>> {
    let mut out = SVec::new(env);
    for node in proof {
        out.push_back(BytesN::from_array(env, node));
    }
    out
}

fn fresh_anchor(env: &Env) -> receipt_anchor::Client<'static> {
    let anchorer = Address::generate(env);
    let id = env.register(receipt_anchor::WASM, ());
    let client = receipt_anchor::Client::new(env, &id);
    client.initialize(&anchorer);
    client
}

fn derive_leaves(seed: &[u8; 32], count: usize) -> Vec<[u8; 32]> {
    (0..count)
        .map(|i| {
            let mut leaf = *seed;
            leaf[0] ^= i as u8;
            leaf[31] = leaf[31].wrapping_add((i as u8).wrapping_mul(17));
            leaf
        })
        .collect()
}

/// Fuzzed 1..=32 leaf batches anchor and verify at random leaf indices, including single-ledger
/// batches (`period_start == period_end`), while tampered leaves and tampered proofs fail closed.
#[test]
fn fuzz_anchor_wasm_random_leaf_batches_and_tamper_negatives() {
    bolero::check!()
        .with_type::<([u8; 32], u8, u8, u64, u64, bool)>()
        .with_iterations(ITERATIONS)
        .for_each(
            |&(seed, count_raw, idx_raw, start_raw, delta_raw, same_ledger)| {
                let env = Env::default();
                env.mock_all_auths();

                let count = 1 + (count_raw as usize % 32);
                let idx = idx_raw as usize % count;
                let leaves = derive_leaves(&seed, count);
                let (root, proofs) = build_merkle_tree(&env, &leaves);

                let period_start = start_raw % 1_000_000;
                let period_end = if same_ledger {
                    period_start
                } else {
                    period_start.saturating_add(delta_raw % 10_000)
                };

                let anchor = fresh_anchor(&env);
                let batch_id = anchor.anchor_batch(
                    &BytesN::from_array(&env, &root),
                    &(count as u32),
                    &period_start,
                    &period_end,
                );

                let leaf = BytesN::from_array(&env, &leaves[idx]);
                let proof = to_soroban_proof(&env, &proofs[idx]);
                assert!(anchor.verify_receipt(&batch_id, &leaf, &proof));

                // Negative 1: tampered leaf must fail verification.
                let mut bad_leaf_bytes = leaves[idx];
                bad_leaf_bytes[idx % 32] ^= 0x01;
                let bad_leaf = BytesN::from_array(&env, &bad_leaf_bytes);
                assert!(!anchor.verify_receipt(&batch_id, &bad_leaf, &proof));

                // Negative 2: tampered proof node (when proof is non-empty) must fail verification.
                if !proofs[idx].is_empty() {
                    let mut bad_proof = proofs[idx].clone();
                    let flip_pos = idx % bad_proof.len();
                    bad_proof[flip_pos][0] ^= 0x80;
                    assert!(!anchor.verify_receipt(
                        &batch_id,
                        &leaf,
                        &to_soroban_proof(&env, &bad_proof),
                    ));

                    // Truncated proof must also fail verification.
                    let truncated = &proofs[idx][..proofs[idx].len() - 1];
                    assert!(!anchor.verify_receipt(
                        &batch_id,
                        &leaf,
                        &to_soroban_proof(&env, truncated),
                    ));
                } else {
                    // Single-leaf batch: non-empty proof must fail verification.
                    let extra_proof = to_soroban_proof(&env, &[[0x42; 32]]);
                    assert!(!anchor.verify_receipt(&batch_id, &leaf, &extra_proof));
                }
            },
        );
}

#[test]
fn anchor_wasm_single_ledger_batch_and_invalid_inputs_fail_closed() {
    let env = Env::default();
    env.mock_all_auths();
    let anchor = fresh_anchor(&env);

    // Edge case: period_start == period_end single-ledger batch with 1 leaf.
    let single_leaf = [0x11u8; 32];
    let (root, proofs) = build_merkle_tree(&env, &[single_leaf]);
    let batch_id = anchor.anchor_batch(&BytesN::from_array(&env, &root), &1, &42, &42);
    assert!(anchor.verify_receipt(
        &batch_id,
        &BytesN::from_array(&env, &single_leaf),
        &to_soroban_proof(&env, &proofs[0]),
    ));

    // Negative: non-existent batch ID must fail closed.
    assert!(anchor
        .try_verify_receipt(
            &(batch_id + 99),
            &BytesN::from_array(&env, &single_leaf),
            &to_soroban_proof(&env, &proofs[0]),
        )
        .is_err());

    // Negative: cross-batch proof/leaf mismatch returns false.
    let other_leaves = [[0x22u8; 32], [0x33u8; 32]];
    let (other_root, _) = build_merkle_tree(&env, &other_leaves);
    let other_batch_id = anchor.anchor_batch(&BytesN::from_array(&env, &other_root), &2, &50, &50);
    assert!(!anchor.verify_receipt(
        &other_batch_id,
        &BytesN::from_array(&env, &single_leaf),
        &to_soroban_proof(&env, &proofs[0]),
    ));

    // Negative: uninitialized ReceiptAnchor fails closed on anchor_batch.
    let uninit_id = env.register(receipt_anchor::WASM, ());
    let uninit_anchor = receipt_anchor::Client::new(&env, &uninit_id);
    assert!(uninit_anchor
        .try_anchor_batch(&BytesN::from_array(&env, &root), &1, &10, &20)
        .is_err());
}
