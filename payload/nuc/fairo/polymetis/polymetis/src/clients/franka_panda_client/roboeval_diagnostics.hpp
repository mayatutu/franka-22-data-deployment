// Field order pinned to the bundled libfranka Errors header.
// No allocation, serialization or device call is performed here.
#pragma once
#include <cstdint>
#include <franka/errors.h>
inline std::uint64_t roboeval_error_mask(const franka::Errors& errors) {
  std::uint64_t mask = 0;
  mask |= std::uint64_t(errors.joint_position_limits_violation) << 0;
  mask |= std::uint64_t(errors.cartesian_position_limits_violation) << 1;
  mask |= std::uint64_t(errors.self_collision_avoidance_violation) << 2;
  mask |= std::uint64_t(errors.joint_velocity_violation) << 3;
  mask |= std::uint64_t(errors.cartesian_velocity_violation) << 4;
  mask |= std::uint64_t(errors.force_control_safety_violation) << 5;
  mask |= std::uint64_t(errors.joint_reflex) << 6;
  mask |= std::uint64_t(errors.cartesian_reflex) << 7;
  mask |= std::uint64_t(errors.max_goal_pose_deviation_violation) << 8;
  mask |= std::uint64_t(errors.max_path_pose_deviation_violation) << 9;
  mask |= std::uint64_t(errors.cartesian_velocity_profile_safety_violation) << 10;
  mask |= std::uint64_t(errors.joint_position_motion_generator_start_pose_invalid) << 11;
  mask |= std::uint64_t(errors.joint_motion_generator_position_limits_violation) << 12;
  mask |= std::uint64_t(errors.joint_motion_generator_velocity_limits_violation) << 13;
  mask |= std::uint64_t(errors.joint_motion_generator_velocity_discontinuity) << 14;
  mask |= std::uint64_t(errors.joint_motion_generator_acceleration_discontinuity) << 15;
  mask |= std::uint64_t(errors.cartesian_position_motion_generator_start_pose_invalid) << 16;
  mask |= std::uint64_t(errors.cartesian_motion_generator_elbow_limit_violation) << 17;
  mask |= std::uint64_t(errors.cartesian_motion_generator_velocity_limits_violation) << 18;
  mask |= std::uint64_t(errors.cartesian_motion_generator_velocity_discontinuity) << 19;
  mask |= std::uint64_t(errors.cartesian_motion_generator_acceleration_discontinuity) << 20;
  mask |= std::uint64_t(errors.cartesian_motion_generator_elbow_sign_inconsistent) << 21;
  mask |= std::uint64_t(errors.cartesian_motion_generator_start_elbow_invalid) << 22;
  mask |= std::uint64_t(errors.cartesian_motion_generator_joint_position_limits_violation) << 23;
  mask |= std::uint64_t(errors.cartesian_motion_generator_joint_velocity_limits_violation) << 24;
  mask |= std::uint64_t(errors.cartesian_motion_generator_joint_velocity_discontinuity) << 25;
  mask |= std::uint64_t(errors.cartesian_motion_generator_joint_acceleration_discontinuity) << 26;
  mask |= std::uint64_t(errors.cartesian_position_motion_generator_invalid_frame) << 27;
  mask |= std::uint64_t(errors.force_controller_desired_force_tolerance_violation) << 28;
  mask |= std::uint64_t(errors.controller_torque_discontinuity) << 29;
  mask |= std::uint64_t(errors.start_elbow_sign_inconsistent) << 30;
  mask |= std::uint64_t(errors.communication_constraints_violation) << 31;
  mask |= std::uint64_t(errors.power_limit_violation) << 32;
  mask |= std::uint64_t(errors.joint_p2p_insufficient_torque_for_planning) << 33;
  mask |= std::uint64_t(errors.tau_j_range_violation) << 34;
  mask |= std::uint64_t(errors.instability_detected) << 35;
  mask |= std::uint64_t(errors.joint_move_in_wrong_direction) << 36;
  mask |= std::uint64_t(errors.cartesian_spline_motion_generator_violation) << 37;
  mask |= std::uint64_t(errors.joint_via_motion_generator_planning_joint_limit_violation) << 38;
  mask |= std::uint64_t(errors.base_acceleration_initialization_timeout) << 39;
  mask |= std::uint64_t(errors.base_acceleration_invalid_reading) << 40;
  return mask;
}
